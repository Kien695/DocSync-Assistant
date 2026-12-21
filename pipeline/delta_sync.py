import logging
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from google.genai import errors, types

from .state_manager import save_state
from .uploader import (
    IndexingFailed,
    UploadError,
    _article_matches,
    _document_name,
    _list_documents,
    _read,
    _wait_for_indexing,
    upload_document,
)


logger = logging.getLogger(__name__)


@contextmanager
def sync_lock(state_path: Path):
    """Use the same local lock as the standalone uploader."""
    lock = state_path.with_name("upload.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        with lock.open("x"):
            pass
    except FileExistsError:
        raise UploadError("Upload lock exists. Verify the previous process stopped before removing a stale lock.") from None
    try:
        yield
    finally:
        lock.unlink()


def pending_record(state: dict) -> dict | None:
    pending = state.get("pending")
    if pending is None:
        return None
    if not isinstance(pending, dict):
        raise UploadError("Invalid synchronization journal.")
    article_id = pending.get("article_id")
    digest = pending.get("sha256")
    if (
        not isinstance(article_id, str) or not re.fullmatch(r"[1-9][0-9]*", article_id)
        or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
    ):
        raise UploadError("Invalid article identity in the synchronization journal.")
    previous = state["articles"].get(article_id, {})
    if pending.get("old_document") != previous.get("document"):
        raise UploadError("Journal does not match the last synchronized Document ID.")
    stage = pending.get("stage")
    if stage not in ("submitting", "indexing", "retiring", "failed"):
        raise UploadError("Unknown synchronization journal stage.")
    store = state["store"]
    if not isinstance(store, str) or not re.fullmatch(r"fileSearchStores/[a-z0-9-]+", store):
        raise UploadError("Invalid store in the synchronization journal.")
    if stage == "indexing":
        operation = pending.get("operation")
        if not isinstance(operation, str) or not re.fullmatch(
            re.escape(store) + r"/(?:upload/)?operations/[a-zA-Z0-9_-]+", operation
        ):
            raise UploadError("Invalid pending Gemini operation name.")
    if "retain_previous" in pending and pending["retain_previous"] is not True:
        raise UploadError("Invalid retention policy in the synchronization journal.")
    if previous and previous["sha256"] is None and not pending.get("retain_previous"):
        raise UploadError("Journal cannot replace an article without a verified baseline.")
    if stage == "retiring":
        _document_name(pending.get("new_document"), store)
    return pending


def _version_name(pending: dict) -> str:
    return f"article-{pending['article_id']}-{pending['sha256']}.md"


def _metadata_values(document, key: str) -> list:
    return [item.string_value for item in document.custom_metadata or [] if item.key == key]


def _confirm_version(document, pending: dict, store: str) -> str:
    name = _document_name(document.name, store)
    if (
        document.state != types.DocumentState.STATE_ACTIVE
        or document.display_name != _version_name(pending)
        or _metadata_values(document, "article_id") != [pending["article_id"]]
        or _metadata_values(document, "sha256") != [pending["sha256"]]
        or name == pending.get("old_document")
    ):
        raise UploadError("Replacement is not confirmed ACTIVE with the expected article and hash.")
    return name


def _finish_pending(client, state: dict, state_path: Path) -> str | None:
    pending = pending_record(state)
    if pending is None:
        return None
    store = state["store"]
    article_id = pending["article_id"]
    logger.info("Processing pending article=%s stage=%s.", article_id, pending["stage"])

    if pending["stage"] in ("submitting", "failed"):
        matches = [doc for doc in _list_documents(client, store) if doc.display_name == _version_name(pending)]
        if pending["stage"] == "failed" and not matches:
            # A confirmed terminal error with no remaining document can be planned again.
            state.pop("pending")
            save_state(state_path, state)
            return None
        if len(matches) != 1:
            raise UploadError("Previous submission is unresolved. No upload was repeated.")
        pending.update(stage="retiring", new_document=_confirm_version(matches[0], pending, store))
        save_state(state_path, state)

    if pending["stage"] == "indexing":
        operation = types.UploadToFileSearchStoreOperation(name=pending["operation"])
        try:
            resource = _wait_for_indexing(client, store, operation, require_active=True)
        except IndexingFailed:
            pending["stage"] = "failed"
            save_state(state_path, state)
            raise
        pending.update(stage="retiring", new_document=resource)
        save_state(state_path, state)

    document = _read(lambda: client.file_search_stores.documents.get(name=pending["new_document"]))
    new_name = _confirm_version(document, pending, store)
    if new_name != pending["new_document"]:
        raise UploadError("Replacement resource does not match the pending journal.")
    old_name = pending["old_document"]
    if old_name and not pending.get("retain_previous"):
        try:
            client.file_search_stores.documents.delete(name=old_name, config={"force": True})
        except errors.APIError as error:
            if error.code != 404:
                raise

    previous = state["articles"].get(article_id, {})
    synchronized = {
        "file": f"article-{article_id}.md",
        "document": new_name,
        "sha256": pending["sha256"],
        "last_synced_at": datetime.now(timezone.utc).isoformat(),
    }
    if old_name:
        synchronized["legacy_document"] = previous.get("legacy_document") or old_name
    if pending.get("retain_previous"):
        synchronized["retained_document"] = old_name
    elif previous.get("retained_document"):
        synchronized["retained_document"] = previous["retained_document"]
    state["articles"][article_id] = synchronized
    state.pop("pending")
    save_state(state_path, state)
    logger.info("Synchronized article=%s.", article_id)
    return "updated" if old_name else "added"


def synchronize(client, state: dict, state_path: Path, articles_dir: Path, changes: dict, counts: dict, *, retain_previous: bool = False) -> None:
    store = state["store"]
    journal = pending_record(state)
    if journal and journal.get("retain_previous") and not retain_previous:
        raise UploadError("Pending legacy migration requires separate reconciliation.")
    _read(lambda: client.file_search_stores.get(name=store))
    completed = _finish_pending(client, state, state_path)
    resumed_id = journal["article_id"] if completed and journal else None
    if completed:
        counts[completed] += 1

    for article_id, change in changes.items():
        if resumed_id == article_id:
            # Finish the approved in-flight version. Plan newer bytes on the next run.
            continue
        previous = state["articles"].get(article_id, {})
        baseline_missing = change["status"] == "BASELINE_REQUIRED" or (
            bool(previous) and previous["sha256"] is None
        )
        if baseline_missing and not retain_previous:
            continue
        if previous.get("sha256") == change["sha256"]:
            continue
        pending = {
            "article_id": article_id,
            "sha256": change["sha256"],
            "old_document": previous.get("document"),
            "stage": "submitting",
        }
        if retain_previous:
            pending["retain_previous"] = True
        # Check the remote inventory before starting a new version.
        known_documents = {pending["old_document"], previous.get("retained_document")}
        for match in _article_matches(client, store, article_id):
            if match["document_id"] not in known_documents:
                raise UploadError(f"Remote document for article {article_id} requires reconciliation.")
        state["pending"] = pending
        save_state(state_path, state)
        operation = upload_document(
            client, store, article_id, articles_dir / change["file"],
            display_name=_version_name(pending), digest=change["sha256"],
        )
        if operation.name:
            pending.update(stage="indexing", operation=operation.name)
            save_state(state_path, state)
        elif not operation.done:
            raise UploadError("Gemini returned no operation name. Submission requires reconciliation.")
        if operation.done:
            try:
                resource = _wait_for_indexing(client, store, operation, require_active=True)
            except IndexingFailed:
                pending["stage"] = "failed"
                save_state(state_path, state)
                raise
            pending.update(stage="retiring", new_document=resource)
            save_state(state_path, state)
        completed = _finish_pending(client, state, state_path)
        counts[completed] += 1
