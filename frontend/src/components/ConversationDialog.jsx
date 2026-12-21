import { useEffect, useRef, useState } from "react";

export function ConversationDialog({ action, onClose, onConfirm }) {
  const dialog = useRef(null);
  const [title, setTitle] = useState(action.title);
  const renaming = action.type === "rename";
  useEffect(() => {
    dialog.current.showModal();
  }, []);

  function confirm(event) {
    event.preventDefault();
    if (renaming && !title.trim()) return;
    onConfirm(title);
  }

  return (
    <dialog ref={dialog} className="dialog" onClose={onClose} aria-labelledby="conversation-dialog-title">
      <form onSubmit={confirm}>
        <h2 id="conversation-dialog-title">{renaming ? "Rename conversation" : "Delete conversation?"}</h2>
        {renaming ? (
          <label className="dialog-label">
            Conversation name
            <input autoFocus value={title} maxLength={80} required onChange={(event) => setTitle(event.target.value)} />
          </label>
        ) : (
          <p>“{action.title}” will be removed from your local history.</p>
        )}
        <div className="dialog-buttons">
          <button type="button" autoFocus={!renaming} className="secondary-button" onClick={onClose}>Cancel</button>
          <button type="submit" disabled={renaming && !title.trim()} className={`primary-button ${renaming ? "" : "danger-button"}`}>
            {renaming ? "Save name" : "Delete chat"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
