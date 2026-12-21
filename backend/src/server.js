import { createApp } from "./app.js";
import { readSettings } from "./config/settings.js";
import { createGeminiService } from "./services/gemini.js";

try {
  const settings = readSettings();
  const app = createApp({ geminiService: createGeminiService(settings) });
  const server = app.listen(settings.port, "127.0.0.1", () => {
    console.info(`Backend listening on http://127.0.0.1:${settings.port} (Gemini live: ${settings.liveEnabled})`);
  });
  server.on("error", () => {
    console.error("Could not start the backend listener.");
    process.exitCode = 1;
  });
} catch {
  console.error("Could not initialize the backend. Check local settings and the shared system prompt.");
  process.exitCode = 1;
}
