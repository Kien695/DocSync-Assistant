export const MAX_MESSAGE_LENGTH = 2000;
export const usesMockChat = import.meta.env.DEV && import.meta.env.MODE === "mock";

export function safeHttpUrl(value) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return null;
    return url;
  } catch {
    return null;
  }
}

export function validCitations(value) {
  if (!Array.isArray(value)) return [];
  const sources = new Map();
  for (const citation of value) {
    if (typeof citation?.title !== "string" || !citation.title.trim()) continue;
    const url = safeHttpUrl(citation.url);
    if (url && !sources.has(url.href)) {
      sources.set(url.href, { title: citation.title.trim(), url: url.href });
    }
    if (sources.size === 3) break;
  }
  return [...sources.values()];
}

export class ChatError extends Error {
  constructor(message) {
    super(message);
    this.name = "ChatError";
  }
}

function readResult(payload) {
  const answer = payload?.data?.answer;
  if (payload?.success !== true || typeof answer !== "string" || !answer.trim()) {
    throw new ChatError("The assistant returned an invalid response. Please try again.");
  }
  return { answer, citations: validCitations(payload.data.citations) };
}

function responseError(status) {
  if (status === 429) return new ChatError("Too many requests. Wait a moment and try again.");
  if (status === 408 || status === 504) return new ChatError("The request timed out. Please try again.");
  if (status === 503) return new ChatError("The assistant is temporarily unavailable. Please try again later.");
  return new ChatError("The assistant could not respond. Please try again.");
}

export async function askChat(message) {
  const baseUrl = (import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:3000").replace(/\/+$/, "");
  const signal = AbortSignal.timeout(60_000);
  try {
    const response = await fetch(`${baseUrl}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
      signal,
    });
    if (!response.ok) throw responseError(response.status);
    return readResult(await response.json());
  } catch (error) {
    if (error instanceof ChatError) throw error;
    if (signal.aborted) throw responseError(504);
    if (error instanceof SyntaxError) throw new ChatError("The assistant returned invalid JSON. Please try again.");
    throw new ChatError("Could not connect. Check your connection and try again.");
  }
}

async function askMockChat(message) {
  await new Promise((resolve) => window.setTimeout(resolve, 650));
  const scenario = new URLSearchParams(window.location.search).get("mock");
  if (scenario === "network") throw new ChatError("Could not connect. Check your connection and try again.");
  if (scenario === "timeout") throw responseError(504);
  if (scenario === "rate-limit") throw responseError(429);

  const isVideo = /video|youtube/i.test(message);
  return readResult({
    success: true,
    data: {
      answer: isVideo
        ? "### Video setup preview\n\nThis is a **mock response** for the frontend demo.\n\n1. Open the sample guide.\n2. Review the example setup checklist."
        : "### Documentation preview\n\nThis is a **mock response** for the frontend demo.\n\n- Open the example citation.\n- Check how formatted answers appear in chat.\n\n```text\nExample code block\n```",
      citations: [{ title: "Example documentation · Mock source", url: "https://example.com/docs/preview" }],
    },
  });
}

export const sendChat = usesMockChat ? askMockChat : askChat;
