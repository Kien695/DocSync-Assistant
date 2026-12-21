import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { after, before, test } from "node:test";
import { chromium } from "playwright-core";
import { createServer } from "vite";

const root = fileURLToPath(new URL("../", import.meta.url));
const screenshots = new URL("../../screenshots/", import.meta.url);
const storageKey = "docsync.chat.v1";
let server;
let browser;
let base;

before(async () => {
  const executablePath = [
    process.env.CHROME_PATH,
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "/usr/bin/chromium",
    "/usr/bin/google-chrome",
  ].find((path) => path && existsSync(path));
  assert.ok(executablePath, "Set CHROME_PATH to a local Chrome, Chromium or Edge executable.");
  server = await createServer({ root, mode: "mock", server: { host: "127.0.0.1", port: 0 } });
  await server.listen();
  base = `http://127.0.0.1:${server.httpServer.address().port}`;
  browser = await chromium.launch({ executablePath, headless: true });
});

after(async () => {
  await browser?.close();
  await server?.close();
});

async function openPage(t, options = {}) {
  const context = await browser.newContext(options);
  const errors = [];
  const unexpectedRequests = [];
  t.after(async () => {
    await context.close();
    assert.deepEqual(errors, [], "Browser console or runtime errors");
    assert.deepEqual(unexpectedRequests, [], "Unexpected Backend or external request");
  });
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== base || url.pathname === "/api/chat") {
      unexpectedRequests.push(url.origin + url.pathname);
      return route.abort();
    }
    return route.continue();
  });
  const page = await context.newPage();
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });
  return page;
}

async function screenshot(page, filename) {
  if (process.env.SAVE_SCREENSHOTS === "1") {
    await page.screenshot({ path: fileURLToPath(new URL(filename, screenshots)), animations: "disabled" });
  }
}

async function send(page, text) {
  const field = page.getByLabel("Message", { exact: true });
  await field.fill(text);
  await field.press("Enter");
}

test("desktop chat supports keyboard, loading, mock citations, copy and persistent history", async (t) => {
  const page = await openPage(t, { viewport: { width: 1440, height: 900 }, permissions: ["clipboard-read", "clipboard-write"] });
  await page.goto(base);
  await page.getByRole("heading", { name: "How can I help?" }).waitFor();
  await screenshot(page, "docsync-desktop.png");
  const field = page.getByLabel("Message", { exact: true });
  await field.fill("How do I add a YouTube video?");
  await field.press("End");
  await field.press("Shift+Enter");
  await field.pressSequentially("Show a demo.");
  assert.equal(await field.inputValue(), "How do I add a YouTube video?\nShow a demo.");
  await field.press("Enter");
  await page.getByRole("status").getByText("Preparing a response…").waitFor();
  await field.fill("Blocked duplicate");
  assert.equal(await page.getByRole("button", { name: "Send message" }).isDisabled(), true);
  await field.press("Enter");
  await page.getByRole("heading", { name: "Video setup preview" }).waitFor();
  assert.equal(await page.getByRole("article", { name: "Your message" }).count(), 1);
  const citation = page.getByRole("link", { name: /Example documentation/ });
  assert.equal(await citation.getAttribute("href"), "https://example.com/docs/preview");
  assert.equal(await citation.getAttribute("target"), "_blank");
  assert.match(await citation.getAttribute("rel"), /noopener/);
  await page.getByRole("button", { name: "Copy response" }).click();
  await page.getByText("Copied", { exact: true }).waitFor();
  assert.match(await page.evaluate(() => navigator.clipboard.readText()), /Video setup preview/);
  await field.clear();
  await screenshot(page, "docsync-chat.png");

  await page.getByRole("button", { name: /^Actions for How do I add/ }).click();
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  await page.getByLabel("Conversation name").fill("Video setup");
  await page.getByRole("button", { name: "Save name" }).click();
  await page.getByRole("button", { name: "New chat" }).click();
  await page.getByRole("heading", { name: "How can I help?" }).waitFor();
  await page.getByRole("button", { name: /Manage assets/ }).click();
  await page.getByRole("heading", { name: "Documentation preview" }).waitFor();
  assert.equal(await page.locator(".markdown pre code").textContent(), "Example code block\n");
  await page.getByRole("button", { name: "Video setup", exact: true }).click();
  await page.getByRole("heading", { name: "Video setup preview" }).waitFor();
  await page.reload();
  await page.getByRole("heading", { name: "Video setup preview" }).waitFor();
  await page.getByRole("button", { name: "Actions for Video setup" }).click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("button", { name: "Delete chat" }).click();
  await page.getByRole("heading", { name: "How can I help?" }).waitFor();
  await page.reload();
  assert.equal(await page.getByRole("button", { name: "Video setup", exact: true }).count(), 0);
  assert.equal(await page.getByRole("button", { name: "How do I manage my assets?", exact: true }).count(), 1);
});

for (const [name, width, height] of [["mobile", 390, 844], ["tablet", 820, 1024]]) {
  test(`${name} viewport has no horizontal overflow and history drawer works`, async (t) => {
    const page = await openPage(t, { viewport: { width, height } });
    await page.goto(base);
    await page.getByRole("heading", { name: "How can I help?" }).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth === innerWidth), true);
    if (name === "mobile") await screenshot(page, "docsync-mobile.png");
    await page.getByRole("button", { name: "Open conversations" }).click();
    await page.getByRole("button", { name: "New chat" }).waitFor();
    await page.keyboard.press("Escape");
    assert.equal(await page.getByRole("button", { name: "Open conversations" }).getAttribute("aria-expanded"), "false");
    await page.getByRole("button", { name: /Connect a screen/ }).click();
    await page.getByRole("heading", { name: "Documentation preview" }).waitFor();
    await page.getByRole("button", { name: "Open conversations" }).click();
    await page.getByRole("button", { name: "How do I connect a screen?", exact: true }).click();
    assert.equal(await page.getByRole("button", { name: "Open conversations" }).getAttribute("aria-expanded"), "false");
  });
}

for (const [scenario, expected] of [
  ["timeout", "The request timed out."],
  ["network", "Could not connect."],
  ["rate-limit", "Too many requests."],
]) {
  test(`mock ${scenario} displays a readable error and leaves input usable`, async (t) => {
    const page = await openPage(t);
    await page.goto(`${base}/?mock=${scenario}`);
    await send(page, "Test an error");
    const alert = page.getByRole("alert");
    await alert.waitFor();
    assert.ok((await alert.textContent()).includes(expected));
    await page.getByLabel("Message", { exact: true }).fill("Try again");
    assert.equal(await page.getByRole("button", { name: "Send message" }).isEnabled(), true);
  });
}

test("corrupt storage and unavailable browser storage recover safely", async (t) => {
  const page = await openPage(t);
  await page.addInitScript((key) => localStorage.setItem(key, "{bad-json"), storageKey);
  await page.goto(base);
  await page.getByRole("heading", { name: "How can I help?" }).waitFor();
  const blocked = await openPage(t);
  await blocked.addInitScript(() => {
    Object.defineProperty(window, "localStorage", { get() { throw new DOMException("Blocked", "SecurityError"); } });
  });
  await blocked.goto(base);
  await blocked.getByText("History cannot be saved on this device").waitFor();
  await send(blocked, "Show an example");
  await blocked.getByRole("heading", { name: "Documentation preview" }).waitFor();
});

test("stored HTML, JavaScript URLs and remote Markdown images never render as active content", async (t) => {
  const page = await openPage(t);
  await page.addInitScript((key) => localStorage.setItem(key, JSON.stringify({
    activeId: "safe",
    conversations: [{
      id: "safe", title: "Safety check",
      messages: [{
        id: "1", role: "assistant",
        content: "### Safe content\n\n<img src=x onerror=alert(1)>\n\n[unsafe](javascript:alert%281%29)\n\n![Unloaded](https://example.invalid/image.png)",
        citations: [{ title: "Unsafe citation", url: "javascript:alert(1)" }],
      }],
    }],
  })), storageKey);
  await page.goto(base);
  await page.getByRole("heading", { name: "Safe content" }).waitFor();
  assert.equal(await page.getByRole("link", { name: "unsafe" }).count(), 0);
  assert.equal(await page.locator("img").count(), 0);
  assert.equal(await page.getByRole("region", { name: "Sources" }).count(), 0);
});

test("a new reply scrolls to the end of a long mobile conversation", async (t) => {
  const page = await openPage(t, { viewport: { width: 390, height: 760 } });
  await page.addInitScript((key) => localStorage.setItem(key, JSON.stringify({
    activeId: "long",
    conversations: [{
      id: "long", title: "Long conversation",
      messages: Array.from({ length: 20 }, (_, index) => ({
        id: String(index), role: index % 2 ? "assistant" : "user",
        content: `Previous message ${index} with enough text to create a scrollable conversation.`,
      })),
    }],
  })), storageKey);
  await page.goto(base);
  const scroll = page.locator(".conversation-scroll");
  assert.ok(await scroll.evaluate((element) => element.scrollHeight > element.clientHeight));
  await scroll.evaluate((element) => { element.scrollTop = 0; });
  await send(page, "Show an example");
  await page.getByRole("heading", { name: "Documentation preview" }).waitFor();
  await page.waitForFunction(() => {
    const element = document.querySelector(".conversation-scroll");
    return element.scrollHeight - element.scrollTop - element.clientHeight < 4;
  });
});
