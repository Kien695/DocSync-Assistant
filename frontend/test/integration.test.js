import assert from "node:assert/strict";
import { once } from "node:events";
import { existsSync } from "node:fs";
import { createServer as createHttpServer } from "node:http";
import { fileURLToPath } from "node:url";
import { after, before, test } from "node:test";
import { chromium } from "playwright-core";
import { createServer } from "vite";
import { createApp } from "../../backend/src/app.js";
import { createGeminiService } from "../../backend/src/services/gemini.js";

const frontend = fileURLToPath(new URL("../", import.meta.url));
let origin;
const store = "fileSearchStores/integration-fixture";
const serverKey = "fixture-server-secret";
const nativeFetch = globalThis.fetch;
const messages = [];
let backend;
let backendOrigin;
let vite;
let browser;
let releaseReply;
let pendingFixture;
let upstreamStatus = 200;

before(async () => {
  const executablePath = [
    process.env.CHROME_PATH,
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/usr/bin/chromium", "/usr/bin/google-chrome",
  ].find((path) => path && existsSync(path));
  assert.ok(executablePath, "Set CHROME_PATH to a local browser executable.");

  globalThis.fetch = async (input, init) => {
    const url = new URL(typeof input === "string" ? input : input.url);
    assert.equal(url.href, "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent");
    const payload = JSON.parse(init.body);
    const headers = new Headers(init.headers);
    assert.equal(headers.get("x-goog-api-key"), serverKey);
    assert.equal(headers.get("x-server-timeout"), "45");
    assert.deepEqual(payload.tools, [{ fileSearch: { fileSearchStoreNames: [store], topK: 6 } }]);
    assert.equal(payload.systemInstruction.parts[0].text, "Integration fixture prompt");
    messages.push(payload.contents);
    if (pendingFixture) await pendingFixture;
    if (upstreamStatus !== 200) {
      return Response.json({
        error: { code: upstreamStatus, message: "Mock upstream failure" },
      }, { status: upstreamStatus });
    }
    return Response.json({ candidates: [{
      content: { role: "model", parts: [{ text: "### Integration fixture\n\n- This response came from the Express route and mocked SDK transport." }] },
      groundingMetadata: {
        groundingChunks: [{ retrievedContext: { title: "article-360051014713.md", fileSearchStore: store } }],
        groundingSupports: [{ groundingChunkIndices: [0] }],
      },
    }] });
  };

  const geminiService = createGeminiService({
    store, apiKey: serverKey, liveEnabled: true, model: "gemini-3.1-flash-lite",
    systemPrompt: "Integration fixture prompt",
  });
  let app;
  backend = createHttpServer((req, res) => app(req, res)).listen(0, "127.0.0.1");
  await once(backend, "listening");
  backendOrigin = `http://127.0.0.1:${backend.address().port}`;
  vite = await createServer({
    root: frontend,
    mode: "development",
    server: { host: "127.0.0.1", port: 0 },
    define: { "import.meta.env.VITE_API_BASE_URL": JSON.stringify(backendOrigin + "/api") },
  });
  await vite.listen();
  origin = `http://127.0.0.1:${vite.httpServer.address().port}`;
  app = createApp({ geminiService, allowedOrigins: [origin], logger: { error() {} } });
  browser = await chromium.launch({ executablePath });
});

after(async () => {
  releaseReply?.();
  globalThis.fetch = nativeFetch;
  await browser?.close();
  await vite?.close();
  if (backend) await new Promise((resolve) => backend.close(resolve));
});

test("real browser and Express use the SDK contract, enforce CORS and save a pending reply to its original chat", async (t) => {
  const health = await nativeFetch(backendOrigin + "/api/health");
  assert.deepEqual(await health.json(), { success: true, data: { status: "ok" } });
  assert.equal(health.status, 200);
  const preflight = await nativeFetch(backendOrigin + "/api/chat", {
    method: "OPTIONS",
    headers: { Origin: origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type" },
  });
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get("access-control-allow-origin"), origin);
  assert.equal(messages.length, 0);

  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  t.after(() => context.close());
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (entry) => {
    if (entry.type() === "error") errors.push(`${entry.text()} (${entry.location().url})`);
  });
  await page.goto(origin + "/?mock=timeout");
  assert.equal(await page.getByText("Demo mode").count(), 0);
  pendingFixture = new Promise((resolve) => { releaseReply = resolve; });
  try {
    const field = page.getByRole("textbox", { name: "Message" });
    await field.fill("Check the fullstack request");
    const incoming = page.waitForRequest((request) => request.url() === backendOrigin + "/api/chat");
    const response = page.waitForResponse((result) => result.url() === backendOrigin + "/api/chat");
    await field.press("Enter");
    const request = await incoming;
    assert.deepEqual(request.postDataJSON(), { message: "Check the fullstack request" });
    assert.doesNotMatch(JSON.stringify(request.headers()), /fixture-server-secret|x-goog-api-key/);
    await page.getByRole("status").getByText("Preparing a response…").waitFor();
    await field.fill("Duplicate submit");
    assert.equal(await page.getByRole("button", { name: "Send message" }).isDisabled(), true);
    await field.press("Enter");
    await page.getByRole("button", { name: "New chat" }).click();
    await page.getByRole("heading", { name: "How can I help?" }).waitFor();

    releaseReply();
    const result = await response;
    assert.equal(result.status(), 200);
    const json = await result.json();
    assert.deepEqual(Object.keys(json.data).sort(), ["answer", "citations"]);
    assert.doesNotMatch(JSON.stringify(json), /fixture-server-secret/);
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("docsync.chat.v1"))
      .conversations[0]?.messages.at(-1)?.role === "assistant");
    assert.equal(await page.getByRole("heading", { name: "How can I help?" }).count(), 1);
    await page.getByRole("button", { name: "Check the fullstack request", exact: true }).click();
    await page.getByRole("heading", { name: "Integration fixture" }).waitFor();
    const citation = page.getByRole("link", { name: /How to Use YouTube with OptiSigns/ });
    assert.match(await citation.getAttribute("href"), /^https:\/\/support\.optisigns\.com\/hc\/en-us\/articles\/360051014713-/);
    assert.equal(await citation.getAttribute("target"), "_blank");
    assert.match(await citation.getAttribute("rel"), /noopener/);
    await page.reload();
    await page.getByRole("heading", { name: "Integration fixture" }).waitFor();
    assert.deepEqual(messages, [[{ role: "user", parts: [{ text: "Check the fullstack request" }] }]]);
    assert.deepEqual(errors, []);
  } finally {
    releaseReply();
    pendingFixture = null;
  }
});

test("connected mobile frontend translates SDK and network failures into user-facing errors", async (t) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.goto(origin);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth === innerWidth), true);
  const field = page.getByRole("textbox", { name: "Message" });
  for (const [status, text] of [
    [504, "The request timed out."],
    [429, "Too many requests."],
    [500, "The assistant could not respond."],
  ]) {
    upstreamStatus = status;
    await field.fill(`Test error ${status}`);
    await field.press("Enter");
    await page.getByRole("alert").getByText(text, { exact: false }).waitFor();
  }
  const beforeNetworkFailure = messages.length;
  await page.route(backendOrigin + "/api/chat", (route) => route.abort());
  await field.fill("Test network failure");
  await field.press("Enter");
  await page.getByRole("alert").getByText("Could not connect.", { exact: false }).waitFor();
  assert.equal(messages.length, beforeNetworkFailure);
});
