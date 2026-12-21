import assert from "node:assert/strict";
import { mkdir, mkdtemp, rmdir, unlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { createGeminiService } from "../src/services/gemini.js";
import { createSourceLookup, extractCitations } from "../src/services/sources.js";

const store = "fileSearchStores/mock-store";
const url = "https://support.optisigns.com/hc/en-us/articles/12-Actual-source";
const source = { title: "Actual source", url };
const metadata = {
  groundingChunks: [
    { retrievedContext: { title: "article-12.md", fileSearchStore: store } },
    { retrievedContext: { title: "article-12.md" } },
    { retrievedContext: { title: "article-13.md" } },
    { retrievedContext: { title: "article-14.md", fileSearchStore: "fileSearchStores/other" } },
  ],
  groundingSupports: [{ groundingChunkIndices: [0, 1, 3, 10, -1] }],
};

async function localSourceLookup(t, fetchSource) {
  const projectRoot = await mkdtemp(join(tmpdir(), "doc-sync-sources-"));
  const articles = join(projectRoot, "pipeline", "articles");
  await mkdir(articles, { recursive: true });
  const articlePath = join(articles, "article-12.md");
  await writeFile(articlePath, `# Actual source\n\nArticle URL: ${url}\n`, "utf8");
  t.after(async () => {
    await unlink(articlePath);
    await rmdir(articles);
    await rmdir(join(projectRoot, "pipeline"));
    await rmdir(projectRoot);
  });
  return createSourceLookup({ projectRoot, store, fetchSource });
}

test("citation extraction deduplicates supports, ignores irrelevant or foreign chunks, and reads actual source metadata", async (t) => {
  const lookup = await localSourceLookup(t, () => assert.fail("Unexpected Zendesk request"));
  assert.deepEqual(await extractCitations(metadata, lookup), [source]);
  assert.deepEqual(await extractCitations({ groundingChunks: metadata.groundingChunks }, lookup), []);
});

test("versioned file names resolve using verified Zendesk metadata when Markdown is absent", async (t) => {
  const externalUrl = "https://support.optisigns.com/hc/en-us/articles/13-Pilot";
  const lookup = await localSourceLookup(t, async (target, options) => {
    assert.match(target, /\/api\/v2\/help_center\/en-us\/articles\/13\.json$/);
    assert.equal(options.redirect, "error");
    return Response.json({ article: { id: 13, title: "Pilot", html_url: externalUrl } });
  });
  const context = { title: `article-13-${"a".repeat(64)}.md` };
  assert.deepEqual(await extractCitations({
    groundingChunks: [{ retrievedContext: context }],
    groundingSupports: [{ groundingChunkIndices: [0] }],
  }, lookup), [{ title: "Pilot", url: externalUrl }]);
  assert.equal(lookup.identify({ ...context, uri: url }), null);
});

test("Zendesk fallback rejects an unverified Article URL", async (t) => {
  const lookup = await localSourceLookup(t, async () => Response.json({
    article: { id: 13, title: "Bad source", html_url: "https://invalid.example/hc/en-us/articles/13" },
  }));
  assert.equal(await lookup.resolveArticle("13"), null);
});

test("SDK JavaScript request carries the configured prompt, model and File Search tool", async (t) => {
  const lookup = await localSourceLookup(t, () => assert.fail("Unexpected Zendesk request"));
  const fakeFetch = t.mock.method(globalThis, "fetch", async (request, init) => {
    const endpoint = new URL(typeof request === "string" ? request : request.url);
    assert.equal(endpoint.origin, "https://generativelanguage.googleapis.com");
    assert.match(endpoint.pathname, /^\/v1beta\/models\/gemini-3\.1-flash-lite:generateContent$/);
    assert.equal(new Headers(init?.headers ?? request.headers).get("x-server-timeout"), "45");
    const body = JSON.parse(init?.body ?? await request.text());
    assert.equal(body.systemInstruction.parts[0].text, "Exact shared prompt fixture");
    assert.equal(body.contents[0].parts[0].text, "Question");
    assert.deepEqual(body.tools, [{ fileSearch: { fileSearchStoreNames: [store], topK: 6 } }]);
    assert.equal(body.generationConfig.maxOutputTokens, 384);
    return Response.json({
      candidates: [{
        content: { role: "model", parts: [{
          text: "Read [the guide](https://invented.example/guide).\nArticle URL: https://invented.example/new",
        }] },
        groundingMetadata: metadata,
      }],
    });
  });
  const service = createGeminiService({
    apiKey: "mock-only", liveEnabled: true, store,
    model: "gemini-3.1-flash-lite", systemPrompt: "Exact shared prompt fixture",
  }, { lookupFactory: async () => lookup });
  assert.deepEqual(await service.chat("Question"), {
    answer: `Read the guide.\n\nArticle URL: ${url}`, citations: [source],
  });
  assert.equal(fakeFetch.mock.callCount(), 1);
});

test("SDK upstream HTTP 504 maps to a sanitized timeout without retrying", async (t) => {
  const fakeFetch = t.mock.method(globalThis, "fetch", async () => Response.json({
    error: { code: 504, status: "DEADLINE_EXCEEDED", message: "mock private upstream diagnostic" },
  }, { status: 504 }));

  const service = createGeminiService({
    apiKey: "mock-only", liveEnabled: true, store,
    model: "gemini-3.1-flash-lite", systemPrompt: "Exact shared prompt fixture",
  }, {
    lookupFactory: () => assert.fail("A failed upstream request must not reach citation parsing"),
  });

  await assert.rejects(service.chat("Question"), {
    status: 504,
    code: "GEMINI_TIMEOUT",
    message: "Gemini did not respond in time.",
  });
  assert.equal(fakeFetch.mock.callCount(), 1);
});
