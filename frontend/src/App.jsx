import { useRef, useState } from "react";
import { PanelLeft, Sparkles } from "lucide-react";
import { ChatMessages, Composer, Welcome } from "./components/ChatPanel.jsx";
import { ConversationDialog } from "./components/ConversationDialog.jsx";
import { Sidebar } from "./components/Sidebar.jsx";
import { useChat } from "./hooks/useChat.js";
import { usesMockChat } from "./services/chatApi.js";

export default function App() {
  const chat = useChat();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [dialog, setDialog] = useState(null);
  const [composerKey, setComposerKey] = useState(0);
  const mobileToggle = useRef(null);

  function closeSidebar() {
    setSidebarOpen(false);
    mobileToggle.current?.focus();
  }

  function selectConversation(id) {
    chat.selectChat(id);
    setComposerKey((value) => value + 1);
    if (sidebarOpen) closeSidebar();
  }

  return (
    <div className="app-shell">
      <Sidebar
        chat={chat}
        open={sidebarOpen}
        close={closeSidebar}
        onSelect={selectConversation}
        onNew={() => selectConversation(null)}
        onManage={(type, id, title) => setDialog({ type, id, title })}
      />
      <main className="workspace">
        <header className="workspace-header">
          <div className="flex min-w-0 items-center gap-3">
            <button
              ref={mobileToggle}
              className="icon-button mobile-toggle"
              type="button"
              aria-label="Open conversations"
              aria-controls="conversation-sidebar"
              aria-expanded={sidebarOpen}
              onClick={() => setSidebarOpen(true)}
            ><PanelLeft size={21} /></button>
            <span className="header-icon"><Sparkles size={16} aria-hidden="true" /></span>
            <span className="workspace-title">{chat.activeChat?.title ?? "Support Assistant"}</span>
          </div>
          {usesMockChat && <span className="mode"><span aria-hidden="true" /> Demo mode</span>}
        </header>

        <div className={`conversation-scroll ${chat.activeChat ? "" : "welcome-scroll"}`}>
          {chat.activeChat ? (
            <ChatMessages messages={chat.activeChat.messages} busy={chat.pendingId === chat.activeId} error={chat.error} />
          ) : <Welcome send={chat.sendMessage} busy={Boolean(chat.pendingId)} />}
        </div>
        <Composer key={composerKey} onSend={chat.sendMessage} busy={Boolean(chat.pendingId)} mock={usesMockChat} />
      </main>
      {dialog && <ConversationDialog
        action={dialog}
        onClose={() => setDialog(null)}
        onConfirm={(title) => {
          if (dialog.type === "rename") chat.renameChat(dialog.id, title);
          else {
            chat.deleteChat(dialog.id);
            if (dialog.id === chat.activeId) setComposerKey((value) => value + 1);
          }
          setDialog(null);
        }}
      />}
    </div>
  );
}
