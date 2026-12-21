import assert from "node:assert/strict";
import { test } from "node:test";
import { once } from "node:events";
import { createApp } from "../src/app.js";
import { createGeminiService } from "../src/services/gemini.js";

const store = "fileSearchStores/mock-store";
const settings = { store, model: "gemini-3.1-flash-lite", systemPrompt: "Shared prompt fixture" };
const source = { title: "Mock source", url: "https://support.optisigns.com/hc/en-us/articles/12-Mock-source" };

async function serve(t, options) {
  const server = createApp({ ...options, allowedOrigins: ["http://localhost:5173", "http://127.0.0.1:5173"] }).listen(0, "127.0.0.1");
  t.after(() => new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve())));
  await once(server, "listening");
  return `http://127.0.0.1:${server.address().port}`;
}

function send(base, body, headers = {}) {
  return fetch(`${base}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}

test("health responds locally without invoking the service", async (t) => {
  const base = await serve(t, { geminiService: { chat() { assert.fail("Unexpected Gemini call"); } } });
  const response = await fetch(`${base}/api/health`);
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { success: true, data: { status: "ok" } });
});

test("chat returns the expected API shape and permits local React CORS", async (t) => {
  const base = await serve(t, { geminiService: {
    async chat(message) {
      assert.equal(message, "Show a video");
      return { answer: "Mock response", citations: [source], apiKey: "never-return-this" };
    },
  } });
  const response = await send(base, { message: "  Show a video  " }, { Origin: "http://localhost:5173" });
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("access-control-allow-origin"), "http://localhost:5173");
  assert.deepEqual(await response.json(), {
    success: true, data: { answer: "Mock response", citations: [source] },
  });
});

const inputCases = [
  ["empty message", { message: "  " }, 400, "INVALID_MESSAGE"],
  ["missing message", {}, 400, "INVALID_MESSAGE"],
  ["wrong message type", { message: 42 }, 400, "INVALID_MESSAGE"],
  ["overlong message", { message: "x".repeat(2001) }, 400, "MESSAGE_TOO_LONG"],
  ["unknown model override", { message: "hello", model: "unapproved" }, 400, "INVALID_REQUEST"],
  ["invalid JSON", '{"message":', 400, "INVALID_JSON"],
  ["oversized body", { message: "x".repeat(9000) }, 413, "PAYLOAD_TOO_LARGE"],
];

for (const [label, body, status, code] of inputCases) {
  test(label, async (t) => {
    const base = await serve(t, { geminiService: { chat() { assert.fail("Invalid request reached Gemini"); } } });
    const response = await send(base, body);
    const data = await response.json();
    assert.equal(response.status, status);
    assert.equal(data.success, false);
    assert.equal(data.error.code, code);
  });
}

test("preflight works for local React and a foreign origin is rejected", async (t) => {
  const base = await serve(t, { geminiService: { chat() { assert.fail("Unexpected request"); } } });
  const preflight = await fetch(`${base}/api/chat`, {
    method: "OPTIONS",
    headers: { Origin: "http://127.0.0.1:5173", "Access-Control-Request-Method": "POST" },
  });
  assert.equal(preflight.status, 204);
  const denied = await send(base, { message: "hello" }, { Origin: "https://example.invalid" });
  assert.equal(denied.status, 403);
  assert.equal(denied.headers.get("access-control-allow-origin"), null);
});

for (const [label, providerError, status, code] of [
  ["timeout", new DOMException("private-timeout-detail", "TimeoutError"), 504, "GEMINI_TIMEOUT"],
  ["rate limit", Object.assign(new Error("private-rate-limit-detail"), { status: 429 }), 429, "GEMINI_RATE_LIMIT"],
  ["provider error", Object.assign(new Error("secret-key-and-upstream-stack"), { status: 500 }), 502, "GEMINI_ERROR"],
]) {
  test(`Gemini ${label} is sanitized in HTTP and logs`, async (t) => {
    const logs = [];
    const client = { models: { async generateContent() { throw providerError; } } };
    const base = await serve(t, {
      geminiService: createGeminiService(settings, { client }),
      logger: { error: (...args) => logs.push(args) },
    });
    const response = await send(base, { message: "sensitive-user-message" });
    const data = await response.json();
    assert.equal(response.status, status);
    assert.equal(data.error.code, code);
    assert.deepEqual(logs, [["Backend request failed", { status, code }]]);
    assert.doesNotMatch(JSON.stringify(data), /private-|secret-key|sensitive-user|stack/);
  });
}

test("chat disabled returns 503 without SDK access", async (t) => {
  const base = await serve(t, {
    geminiService: createGeminiService({ ...settings, liveEnabled: false }),
    logger: { error() {} },
  });
  const response = await send(base, { message: "hello" });
  assert.equal(response.status, 503);
  assert.equal((await response.json()).error.code, "GEMINI_DISABLED");
});
