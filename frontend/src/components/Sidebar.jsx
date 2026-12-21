import { useEffect, useRef, useState } from "react";
import { FolderClock, Layers3, LockKeyhole, MessageSquare, MoreHorizontal, Pencil, Plus, Trash2, X } from "lucide-react";

export function Sidebar({ chat, open, close, onSelect, onNew, onManage }) {
  const [menuId, setMenuId] = useState(null);
  const menuRef = useRef(null);
  const newButton = useRef(null);

  useEffect(() => {
    if (open) newButton.current?.focus();
  }, [open]);

  useEffect(() => {
    if (!menuId) return;
    const dismiss = (event) => {
      if (!menuRef.current?.contains(event.target)) setMenuId(null);
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [menuId]);

  return (
    <>
      {open && <button type="button" className="sidebar-backdrop" aria-label="Close conversation sidebar" onClick={close} />}
      <aside
        id="conversation-sidebar"
        aria-label="Conversations"
        className={`sidebar ${open ? "sidebar-open" : ""}`}
        onKeyDown={(event) => {
          if (event.key !== "Escape") return;
          if (menuId) setMenuId(null);
          else if (open) close();
        }}
      >
        <div className="flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <div className="brand-mark"><Layers3 size={21} strokeWidth={1.9} aria-hidden="true" /></div>
            <div className="min-w-0">
              <div className="brand-name">DocSync</div>
              <div className="brand-subtitle">Assistant</div>
            </div>
          </div>
          <button type="button" className="icon-button sidebar-close" aria-label="Close sidebar" onClick={close}><X size={19} /></button>
        </div>

        <button ref={newButton} type="button" className="new-chat" onClick={() => { setMenuId(null); onNew(); }}>
          <Plus size={19} strokeWidth={2} aria-hidden="true" /> New chat
        </button>

        <section className="history" aria-label="Chat history">
          <h2 className="section-label"><FolderClock size={15} aria-hidden="true" /> Chat history</h2>
          {chat.conversations.length === 0 ? (
            <p className="history-empty">No conversations yet.</p>
          ) : (
            <ul className="flex flex-col gap-1">
              {chat.conversations.map(({ id, title }) => (
                <li className={`history-row ${chat.activeId === id ? "history-active" : ""}`} key={id}>
                  <button
                    type="button"
                    className="history-select"
                    aria-current={chat.activeId === id ? "page" : undefined}
                    title={title}
                    onClick={() => { setMenuId(null); onSelect(id); }}
                  >
                    <MessageSquare size={16} aria-hidden="true" />
                    <span className="truncate">{title}</span>
                  </button>
                  <div className="history-actions" ref={menuId === id ? menuRef : null}>
                    <button
                      type="button"
                      className="icon-button"
                      aria-label={`Actions for ${title}`}
                      aria-expanded={menuId === id}
                      onClick={() => setMenuId(menuId === id ? null : id)}
                    ><MoreHorizontal size={17} /></button>
                    {menuId === id && (
                      <div className="history-menu">
                        <button type="button" onClick={() => { setMenuId(null); onManage("rename", id, title); }}>
                          <Pencil size={15} aria-hidden="true" /> Rename
                        </button>
                        <button type="button" className="danger-text" onClick={() => { setMenuId(null); onManage("delete", id, title); }}>
                          <Trash2 size={15} aria-hidden="true" /> Delete
                        </button>
                      </div>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <div className="sidebar-foot">
          <LockKeyhole size={16} aria-hidden="true" />
          <span>{chat.storageAvailable ? "History stays on this device" : "History cannot be saved on this device"}</span>
        </div>
      </aside>
    </>
  );
}
