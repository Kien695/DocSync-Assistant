import { useEffect, useRef, useState } from "react";
import {
  ArrowDownRight, ArrowUp, BookOpen, CalendarDays, Check, CircleAlert, Copy,
  ExternalLink, Files, Monitor, Play, Sparkles, UserRound,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import { MAX_MESSAGE_LENGTH, safeHttpUrl } from "../services/chatApi.js";

const prompts = [
  { icon: Play, label: "Add a YouTube video", detail: "Bring video into your signage", question: "How do I add a YouTube video?" },
  { icon: Monitor, label: "Connect a screen", detail: "Get your first display online", question: "How do I connect a screen?" },
  { icon: CalendarDays, label: "Schedule a playlist", detail: "Plan when content appears", question: "How do I schedule a playlist?" },
  { icon: Files, label: "Manage assets", detail: "Organize your media library", question: "How do I manage my assets?" },
];

const markdownComponents = {
  a: ({ href, children }) => {
    const url = safeHttpUrl(href);
    return url ? <a href={url.href} target="_blank" rel="noopener noreferrer">{children}</a> : <span>{children}</span>;
  },
  // Model-supplied image URLs are not loaded by the browser.
  img: ({ alt }) => alt ? <span>{alt}</span> : null,
};

export function Welcome({ send, busy }) {
  return (
    <section className="welcome" aria-labelledby="welcome-heading">
      <div className="welcome-mark"><Sparkles size={28} strokeWidth={1.7} aria-hidden="true" /></div>
      <h1 id="welcome-heading">How can I help?</h1>
      <p>Ask a question about digital signage, or start with a suggestion below.</p>
      <div className="prompt-grid" aria-label="Suggested questions">
        {prompts.map(({ icon: Icon, label, detail, question }) => (
          <button type="button" key={label} className="prompt-card" disabled={busy} onClick={() => send(question)}>
            <span className="prompt-icon"><Icon size={19} strokeWidth={1.8} aria-hidden="true" /></span>
            <span className="prompt-text"><strong>{label}</strong><span>{detail}</span></span>
            <ArrowDownRight className="prompt-arrow" size={16} aria-hidden="true" />
          </button>
        ))}
      </div>
    </section>
  );
}

function Citations({ citations }) {
  const validSources = citations.flatMap((source) => {
    const url = safeHttpUrl(source.url);
    return url ? [{ title: source.title, url }] : [];
  });
  if (!validSources.length) return null;
  return (
    <section className="sources" aria-label="Sources">
      <h3 className="section-label"><BookOpen size={15} aria-hidden="true" /> Sources</h3>
      <div className="grid gap-2 sm:grid-cols-2">
        {validSources.map(({ title, url }) => (
          <a className="source-card" key={url.href} href={url.href} target="_blank" rel="noopener noreferrer">
            <span className="source-icon"><BookOpen size={16} aria-hidden="true" /></span>
            <span className="source-text"><strong>{title}</strong><span>{url.href}</span></span>
            <ExternalLink size={14} className="shrink-0" aria-label="Opens in a new tab" />
          </a>
        ))}
      </div>
    </section>
  );
}

function ChatMessage({ message }) {
  const assistant = message.role === "assistant";
  const [copyStatus, setCopyStatus] = useState("");

  async function copy() {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopyStatus("Copied");
    } catch {
      setCopyStatus("Copy unavailable");
    }
  }

  return (
    <article className={`message ${assistant ? "message-assistant" : "message-user"}`} aria-label={assistant ? "Assistant message" : "Your message"}>
      <div className="message-avatar">{assistant ? <Sparkles size={17} aria-hidden="true" /> : <UserRound size={17} aria-hidden="true" />}</div>
      <div className="message-content">
        <h2>{assistant ? "DocSync Assistant" : "You"}</h2>
        <div className={assistant ? "markdown" : "user-body"}>
          {assistant ? <ReactMarkdown skipHtml components={markdownComponents}>{message.content}</ReactMarkdown> : message.content}
        </div>
        {assistant && <>
          <Citations citations={message.citations} />
          <button type="button" className="copy-button" onClick={copy} aria-label="Copy response">
            {copyStatus === "Copied" ? <Check size={15} aria-hidden="true" /> : <Copy size={15} aria-hidden="true" />}
            <span aria-live="polite">{copyStatus || "Copy"}</span>
          </button>
        </>}
      </div>
    </article>
  );
}

export function ChatMessages({ messages, busy, error }) {
  const end = useRef(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages, busy, error]);
  return (
    <div className="transcript" role="log" aria-label="Chat messages">
      {messages.map((message) => <ChatMessage key={message.id} message={message} />)}
      {busy && <div className="loading" role="status"><span className="spinner" aria-hidden="true" /> Preparing a response…</div>}
      {error && <div className="chat-error" role="alert"><CircleAlert size={18} aria-hidden="true" /> {error}</div>}
      <div className="transcript-end" ref={end} aria-hidden="true" />
    </div>
  );
}

export function Composer({ onSend, busy, mock }) {
  const [draft, setDraft] = useState("");

  function submit(event) {
    event.preventDefault();
    if (busy || !draft.trim()) return;
    onSend(draft);
    setDraft("");
  }

  return (
    <div className="composer-area">
      <form className="composer" onSubmit={submit} aria-label="Send a chat message">
        <label className="sr-only" htmlFor="chat-message">Message</label>
        <textarea
          id="chat-message"
          placeholder="Ask a question…"
          rows={2}
          maxLength={MAX_MESSAGE_LENGTH}
          value={draft}
          aria-describedby="chat-keyboard"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form.requestSubmit();
            }
          }}
        />
        <button className="send-button" type="submit" aria-label="Send message" disabled={busy || !draft.trim()}>
          <ArrowUp size={21} strokeWidth={2.3} aria-hidden="true" />
        </button>
      </form>
      <div className="composer-note" id="chat-keyboard">
        <span>{mock ? "Demo responses use sample data." : "Each question is sent independently."}</span>
        <span className="keyboard-hint"><kbd>Enter</kbd> to send <span aria-hidden="true">·</span> <kbd>Shift + Enter</kbd> for a new line</span>
      </div>
    </div>
  );
}
