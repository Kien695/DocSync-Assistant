import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import dotenv from "dotenv";

export const projectRoot = fileURLToPath(new URL("../../../", import.meta.url));
export const apiVersion = "v1beta";
// Match the deadline used by the successful Python File Search test.
export const timeoutMs = 45_000;
export const maxOutputTokens = 384;

export function readSettings() {
  dotenv.config({ path: new URL("../../../.env", import.meta.url), quiet: true });
  const liveEnabled = process.env.GEMINI_LIVE_ENABLED === "1";
  const apiKey = process.env.GEMINI_API_KEY?.trim();
  const store = process.env.GEMINI_FILE_SEARCH_STORE?.trim();
  const model = process.env.GEMINI_MODEL?.trim() || "gemini-3.1-flash-lite";
  const port = Number(process.env.PORT ?? 3000);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("Invalid backend port.");
  }
  if (liveEnabled && (!apiKey || !/^fileSearchStores\/[a-z0-9-]+$/.test(store ?? ""))) {
    throw new Error("Gemini server settings are incomplete.");
  }
  return {
    apiKey,
    store,
    model,
    liveEnabled,
    port,
    systemPrompt: readFileSync(new URL("../../../prompts/system_prompt.txt", import.meta.url), "utf8"),
  };
}
