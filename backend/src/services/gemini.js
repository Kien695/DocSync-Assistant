import { GoogleGenAI } from "@google/genai";
import { apiVersion, maxOutputTokens, projectRoot, timeoutMs } from "../config/settings.js";
import { HttpError } from "../middleware/http.js";
import { createSourceLookup, extractCitations } from "./sources.js";

function upstreamError(error, signal) {
  if (signal.aborted || ["AbortError", "TimeoutError"].includes(error?.name) ||
      [408, 504].includes(Number(error?.status))) {
    return new HttpError(504, "GEMINI_TIMEOUT", "Gemini did not respond in time.");
  }
  if (Number(error?.status) === 429) {
    return new HttpError(429, "GEMINI_RATE_LIMIT", "Gemini rate limit reached. Please try again later.");
  }
  return new HttpError(502, "GEMINI_ERROR", "Gemini could not answer the request.");
}

function cleanAnswer(answer, citations) {
  const verifiedUrls = new Set(citations.map(({ url }) => url));
  const text = answer.split(/\r?\n/)
    .filter((line) => !/\bArticle URL\s*:/i.test(line))
    .join("\n")
    .replace(/\[([^\]\n]*)\]\([^\)\n]*\)/g, "$1")
    .replace(/https?:\/\/[^\s<>\[\]()]+/gi, (url) => verifiedUrls.has(url) ? url : "[link omitted]")
    .trim();
  const citationLines = citations.map(({ url }) => `Article URL: ${url}`);
  return [text, citationLines.join("\n")].filter(Boolean).join("\n\n");
}

export function createGeminiService(settings, { client, lookupFactory = createSourceLookup } = {}) {
  const { apiKey, store, model, systemPrompt, liveEnabled } = settings;
  if (!client && !liveEnabled) {
    return {
      async chat() {
        throw new HttpError(503, "GEMINI_DISABLED", "Live Gemini requests are disabled.");
      },
    };
  }
  const genai = client ?? new GoogleGenAI({
    apiKey,
    vertexai: false,
    apiVersion,
    httpOptions: { timeout: timeoutMs, retryOptions: { attempts: 1 } },
  });

  return {
    async chat(message) {
      const signal = AbortSignal.timeout(timeoutMs);
      let response;
      try {
        response = await genai.models.generateContent({
          model,
          contents: message,
          config: {
            systemInstruction: systemPrompt,
            tools: [{ fileSearch: { fileSearchStoreNames: [store], topK: 6 } }],
            maxOutputTokens,
            thinkingConfig: { thinkingLevel: "MINIMAL" },
            abortSignal: signal,
          },
        });
        if (!response.text?.trim()) throw new Error("Missing response text.");
      } catch (error) {
        throw upstreamError(error, signal);
      }
      const metadata = response.candidates?.[0]?.groundingMetadata;
      const citations = metadata?.groundingSupports?.length
        ? await extractCitations(metadata, await lookupFactory({ projectRoot, store }))
        : [];
      const answer = cleanAnswer(response.text, citations);
      if (!answer) throw new HttpError(502, "GEMINI_ERROR", "Gemini did not provide a usable answer.");
      return { answer, citations };
    },
  };
}
