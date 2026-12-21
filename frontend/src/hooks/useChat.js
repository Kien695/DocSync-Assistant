import { useEffect, useRef, useState } from "react";
import { sendChat, ChatError, MAX_MESSAGE_LENGTH, validCitations } from "../services/chatApi.js";

export const STORAGE_KEY = "docsync.chat.v1";

function emptyHistory() {
  return { activeId: null, conversations: [] };
}

function readHistory() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw === null) return emptyHistory();
    const saved = JSON.parse(raw);
    if (!Array.isArray(saved?.conversations)) return emptyHistory();
    const conversations = new Map();
    for (const entry of saved.conversations) {
      if (typeof entry?.id !== "string" || !entry.id || typeof entry.title !== "string" ||
          !entry.title.trim() || !Array.isArray(entry.messages)) continue;
      const messages = new Map();
      for (const message of entry.messages) {
        if (typeof message?.id !== "string" || !["user", "assistant"].includes(message.role) ||
            typeof message.content !== "string" || !message.content.trim()) continue;
        messages.set(message.id, {
          id: message.id, role: message.role, content: message.content,
          citations: validCitations(message.citations),
        });
      }
      if (messages.size) {
        conversations.set(entry.id, {
          id: entry.id, title: entry.title.trim().slice(0, 80), messages: [...messages.values()],
        });
      }
    }
    return {
      activeId: conversations.has(saved.activeId) ? saved.activeId : null,
      conversations: [...conversations.values()],
    };
  } catch {
    return emptyHistory();
  }
}

export function useChat() {
  const [history, setHistory] = useState(readHistory);
  const [pendingId, setPendingId] = useState(null);
  const [failure, setFailure] = useState(null);
  const [storageAvailable, setStorageAvailable] = useState(true);
  const requestPending = useRef(false);
  const activeChat = history.conversations.find(({ id }) => id === history.activeId);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(history));
      setStorageAvailable(true);
    } catch {
      setStorageAvailable(false);
    }
  }, [history]);

  function selectChat(id) {
    setHistory((current) => ({ ...current, activeId: id }));
  }

  function renameChat(id, title) {
    const name = title.trim().slice(0, 80);
    if (!name) return;
    setHistory((current) => ({
      ...current,
      conversations: current.conversations.map((entry) => entry.id === id ? { ...entry, title: name } : entry),
    }));
  }

  function deleteChat(id) {
    setHistory((current) => ({
      activeId: current.activeId === id ? null : current.activeId,
      conversations: current.conversations.filter((entry) => entry.id !== id),
    }));
  }

  async function sendMessage(text) {
    const content = text.trim();
    if (!content || content.length > MAX_MESSAGE_LENGTH || requestPending.current) return;

    requestPending.current = true;
    const id = activeChat?.id ?? crypto.randomUUID();
    const title = content.replace(/\s+/g, " ");
    const userMessage = { id: crypto.randomUUID(), role: "user", content, citations: [] };
    setFailure(null);
    setPendingId(id);
    setHistory((current) => {
      const previous = current.conversations.find((entry) => entry.id === id);
      const entry = previous ?? {
        id, title: title.length > 55 ? `${title.slice(0, 54).trimEnd()}…` : title, messages: [],
      };
      return {
        activeId: id,
        conversations: [
          { ...entry, messages: [...entry.messages, userMessage] },
          ...current.conversations.filter((item) => item.id !== id),
        ],
      };
    });
    try {
      const { answer, citations } = await sendChat(content);
      const reply = { id: crypto.randomUUID(), role: "assistant", content: answer, citations };
      setHistory((current) => ({
        ...current,
        conversations: current.conversations.map((entry) => entry.id === id
          ? { ...entry, messages: [...entry.messages, reply] }
          : entry),
      }));
    } catch (error) {
      setFailure({
        id,
        message: error instanceof ChatError ? error.message : "Something went wrong. Please try again.",
      });
    } finally {
      requestPending.current = false;
      setPendingId(null);
    }
  }

  return {
    ...history, activeChat, pendingId, storageAvailable,
    error: failure?.id === history.activeId ? failure.message : null,
    selectChat, renameChat, deleteChat, sendMessage,
  };
}
