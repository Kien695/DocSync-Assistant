import hashlib
import json
import logging
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile


PIPELINE_DIR = Path(__file__).resolve().parent
ARTICLES_DIR = PIPELINE_DIR / "articles"
UPLOAD_MAPPING_PATH = PIPELINE_DIR / ".gemini-upload" / "state.json"
SYNC_STATE_PATH = UPLOAD_MAPPING_PATH.with_name("sync-state.json")
ARTICLE_FILENAME = re.compile(r"article-([1-9][0-9]*)\.md")


class StateError(ValueError):
    """The state cannot be safely used to classify articles."""


def markdown_sha256(path: Path) -> str:
    with path.open("rb") as markdown:
        return hashlib.file_digest(markdown, hashlib.sha256).hexdigest()


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (UnicodeError, json.JSONDecodeError) as error:
        raise StateError(f"Invalid JSON in {path.name}.") from error
    if not isinstance(data, dict) or not isinstance(data.get("articles"), dict) or "store" not in data:
        raise StateError(f"Missing store or articles object in {path.name}.")
    return data


def _validate_identity(store: str | None, article_id: str, record: dict) -> None:
    if not isinstance(article_id, str) or not re.fullmatch(r"[1-9][0-9]*", article_id):
        raise StateError("Invalid Article ID in state.")
    if not isinstance(store, str) or not re.fullmatch(r"fileSearchStores/[a-z0-9-]+", store):
        raise StateError("Invalid File Search Store name in state.")
    if not isinstance(record, dict) or record.get("file") != f"article-{article_id}.md":
        raise StateError(f"Missing or invalid filename for article {article_id}.")
    document = record.get("document")
    if not isinstance(document, str) or not re.fullmatch(re.escape(store) + r"/documents/[a-z0-9-]+", document):
        raise StateError(f"Missing or invalid Document resource name for article {article_id}.")


def _validate_sync_state(state: dict) -> None:
    store, articles = state.get("store"), state.get("articles")
    if not isinstance(articles, dict) or "store" not in state:
        raise StateError("Sync state requires store and articles fields.")
    if (store is not None or articles) and (
        not isinstance(store, str) or not re.fullmatch(r"fileSearchStores/[a-z0-9-]+", store)
    ):
        raise StateError("Invalid File Search Store name in sync state.")
    for article_id, record in articles.items():
        _validate_identity(store, article_id, record)
        digest, timestamp = record.get("sha256"), record.get("last_synced_at")
        if digest is None and timestamp is None and {"sha256", "last_synced_at"} <= record.keys():
            continue
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise StateError(f"Missing or invalid SHA-256 for article {article_id}.")
        try:
            if not isinstance(timestamp, str) or datetime.fromisoformat(timestamp).utcoffset() is None:
                raise ValueError
        except ValueError as error:
            raise StateError(f"Missing or invalid last synced timestamp for article {article_id}.") from error


def load_state(path: Path, upload_mapping_path: Path | None = None) -> dict:
    """Load verified hashes, then import legacy identities without inventing baselines."""
    state = _read_json(path)
    if state is None:
        state = {"store": None, "articles": {}}
    _validate_sync_state(state)
    mapping = _read_json(upload_mapping_path) if upload_mapping_path is not None else None
    if mapping is None:
        return state

    store = mapping["store"]
    if not isinstance(store, str) or not re.fullmatch(r"fileSearchStores/[a-z0-9-]+", store):
        raise StateError("Invalid File Search Store name in upload mapping.")
    if state["store"] not in (None, store):
        raise StateError("Sync state and upload mapping point to different stores.")
    state["store"] = store
    for article_id, record in mapping["articles"].items():
        if not isinstance(record, dict) or record.get("status") != "indexed":
            raise StateError(f"Upload status for article {article_id} requires reconciliation.")
        _validate_identity(store, article_id, record)
        current = state["articles"].get(article_id)
        if current is not None and record["document"] not in (
            current["document"], current.get("legacy_document")
        ):
            raise StateError(f"Conflicting Document resource names for article {article_id}.")
        if current is None:
            state["articles"][article_id] = {
                "file": record["file"],
                "document": record["document"],
                "sha256": None,
                "last_synced_at": None,
            }
    return state


def save_state(path: Path, state: dict) -> None:
    """Persist an explicitly supplied state via atomic replacement."""
    _validate_sync_state(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(state, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def detect_changes(articles_dir: Path, state: dict) -> dict[str, dict]:
    """Classify current bytes without editing the state or removing absent articles."""
    if not articles_dir.is_dir():
        raise StateError("Markdown article directory does not exist.")
    results = {}
    for path in sorted(articles_dir.glob("*.md")):
        match = ARTICLE_FILENAME.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file():
            raise StateError(f"Invalid article file: {path.name}.")
        article_id = match[1]
        digest = markdown_sha256(path)
        previous = state["articles"].get(article_id)
        if previous is None:
            status = "NEW"
        elif previous["sha256"] is None:
            status = "BASELINE_REQUIRED"
        elif previous["sha256"] != digest:
            status = "UPDATED"
        else:
            status = "UNCHANGED"
        results[article_id] = {"file": path.name, "sha256": digest, "status": status}
    return results


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        state = load_state(SYNC_STATE_PATH, UPLOAD_MAPPING_PATH)
        results = detect_changes(ARTICLES_DIR, state)
    except (OSError, StateError) as error:
        logging.error("Change detection stopped: %s", error)
        return 1
    counts = Counter(result["status"] for result in results.values())
    for status in ("NEW", "UPDATED", "UNCHANGED", "BASELINE_REQUIRED"):
        logging.info("%s: %d", status, counts[status])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
