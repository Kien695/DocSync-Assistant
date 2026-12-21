import argparse
import json
import logging
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import monotonic, sleep

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from httpx2 import RequestError

if __package__:
    from .setup_gemini import API_VERSION, ENV_PATH, STORE_ENV_VAR
else:
    from setup_gemini import API_VERSION, ENV_PATH, STORE_ENV_VAR

ARTICLES_DIR = Path(__file__).resolve().parent / "articles"
STATE_DIR = ARTICLES_DIR.parent / ".gemini-upload"
YOUTUBE_ARTICLE_ID = "360051014713"
MAX_FILE_BYTES = 100_000_000
POLL_TIMEOUT = 300
POLL_INTERVAL = 3
logger = logging.getLogger(__name__)


class UploadError(RuntimeError):
    """Setup, reconciliation or verification failed."""


class IndexingFailed(UploadError):
    """Gemini explicitly reported an indexing failure."""


def _stop_if_transfer_is_ambiguous(response) -> None:
    command = response.request.headers.get("X-Goog-Upload-Command", "")
    if "finalize" in command and not response.headers.get("X-Goog-Upload-Status"):
        # The SDK resends the final transfer if this status header is absent.
        if response.is_error:
            response.read()
            errors.APIError.raise_for_response(response)
        raise UploadError("Transfer outcome is ambiguous. Reconcile the journal without repeating it.")


def local_articles() -> dict[str, Path]:
    articles = {}
    for path in sorted(ARTICLES_DIR.glob("*.md")):
        match = re.fullmatch(r"article-([1-9][0-9]*)\.md", path.name)
        if not match or path.is_symlink() or not path.is_file():
            raise UploadError(f"Invalid article file: {path.name}.")
        article_id = match[1]
        if path.stat().st_size > MAX_FILE_BYTES:
            raise UploadError(f"{path.name} exceeds the 100 MB file limit.")
        parts = path.read_text(encoding="utf-8").split("\n\n", 4)
        if (
            len(parts) != 5
            or not parts[0].startswith("# ")
            or parts[1] != f"Article ID: {article_id}"
            or not re.fullmatch(r"Article URL: https?://\S+", parts[2])
            or not parts[3].startswith("Updated At: ")
            or not parts[4].strip()
        ):
            raise UploadError(f"Invalid Markdown metadata or body in {path.name}.")
        articles[article_id] = path
    if not articles:
        raise UploadError("No local Markdown articles found.")
    return articles


def _retry_delay(error: errors.APIError, attempt: int) -> float:
    headers = getattr(error.response, "headers", None) or {}
    value = headers.get("Retry-After")
    if value:
        if value.isascii() and value.isdecimal():
            return int(value)
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(0, (retry_at - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, OverflowError):
            pass
    return 2 ** attempt


def _read(action):
    """Retry only idempotent reads on transient errors."""
    for attempt in range(3):
        try:
            return action()
        except (errors.APIError, RequestError) as error:
            if isinstance(error, errors.APIError):
                if error.code not in (429, 500, 502, 503, 504):
                    raise
                delay = _retry_delay(error, attempt)
                reason = f"HTTP {error.code}"
            else:
                delay = 2 ** attempt
                reason = type(error).__name__
            if attempt == 2 or delay > 60:
                raise
            logger.warning("Gemini read returned %s. Retrying in %.1fs.", reason, delay)
            sleep(delay)


def _save_state(path: Path, state: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _document_name(name: str | None, store: str) -> str:
    if not name or not re.fullmatch(re.escape(store) + r"/documents/[a-z0-9-]+", name):
        raise UploadError("Gemini did not return a document resource name in the configured store.")
    return name


def upload_document(
    client, store: str, article_id: str, path: Path, *,
    display_name: str | None = None, digest: str | None = None,
):
    metadata = [types.CustomMetadata(key="article_id", string_value=article_id)]
    if digest is not None:
        metadata.append(types.CustomMetadata(key="sha256", string_value=digest))
    return client.file_search_stores.upload_to_file_search_store(
        file_search_store_name=store,
        file=path,
        config=types.UploadToFileSearchStoreConfig(
            display_name=display_name or path.name,
            mime_type="text/markdown",
            custom_metadata=metadata,
            chunking_config=types.ChunkingConfig(
                white_space_config=types.WhiteSpaceConfig(
                    max_tokens_per_chunk=500,
                    max_overlap_tokens=100,
                ),
            ),
        ),
    )


def _wait_for_indexing(client, store: str, operation, *, require_active: bool = False) -> str:
    deadline = monotonic() + POLL_TIMEOUT
    while not operation.done:
        if not operation.name or monotonic() >= deadline:
            raise UploadError("Indexing status unresolved. Rerun to resume the saved operation.")
        sleep(POLL_INTERVAL)
        operation = _read(lambda: client.operations.get(operation))
    if operation.error is not None:
        raise IndexingFailed(f"Gemini indexing failed (operation code {operation.error.get('code', 'unknown')}).")
    name = _document_name(operation.response.document_name if operation.response else None, store)
    while True:
        try:
            document = _read(lambda: client.file_search_stores.documents.get(name=name))
        except errors.APIError as error:
            if error.code != 404:
                raise
        else:
            if document.state == types.DocumentState.STATE_ACTIVE or (
                document.state is None and not require_active
            ):
                return name
            if document.state == types.DocumentState.STATE_FAILED:
                raise IndexingFailed("Gemini reported a failed document.")
        if monotonic() >= deadline:
            raise UploadError("Completed operation could not be verified in the store before timeout.")
        sleep(POLL_INTERVAL)


def _list_documents(client, store: str) -> list:
    pager = _read(lambda: client.file_search_stores.documents.list(parent=store))
    documents = []
    seen_tokens = set()
    seen_names = set()
    while True:
        for document in pager.page:
            name = _document_name(document.name, store)
            if name in seen_names:
                raise UploadError("Document inventory repeated a resource name.")
            seen_names.add(name)
            documents.append(document)
        token = pager.config.get("page_token")
        if not token:
            return documents
        if token in seen_tokens:
            raise UploadError("Document inventory repeated a page token.")
        seen_tokens.add(token)
        _read(pager.next_page)


def _article_matches(client, store: str, article_id: str) -> list[dict]:
    legacy_name = f"article-{article_id}.md"
    version_name = re.compile(rf"article-{re.escape(article_id)}-[0-9a-fA-F]{{64}}\.md")
    matches = []
    for document in _list_documents(client, store):
        reasons = []
        if any(item.key == "article_id" and item.string_value == article_id for item in document.custom_metadata or []):
            reasons.append("article_id_metadata")
        if document.display_name == legacy_name:
            reasons.append("legacy_filename")
        if version_name.fullmatch(document.display_name or ""):
            reasons.append("versioned_filename")
        if reasons:
            matches.append({
                "document_id": document.name,
                "display_name": document.display_name,
                "state": document.state,
                "reasons": reasons,
            })
    return matches


def upload_articles(client, store: str, articles: dict[str, Path]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = STATE_DIR / "upload.lock"
    try:
        handle = lock.open("x")
    except FileExistsError:
        raise UploadError("An upload is running or left a lock after interruption. Check it before resuming.") from None

    state_path = STATE_DIR / "state.json"
    sent = indexed = failed = skipped = 0
    started = monotonic()
    try:
        with handle:
            handle.write(str(os.getpid()) + "\n")
        state = (
            json.loads(state_path.read_text(encoding="utf-8"))
            if state_path.exists()
            else {"store": store, "articles": {}}
        )
        if state["store"] != store:
            raise UploadError("The local upload journal belongs to a different store.")
        entries = state["articles"]
        remote = defaultdict(list)
        for document in _list_documents(client, store):
            remote[document.display_name].append(document)

        for article_id, path in articles.items():
            matches = remote[path.name]
            record = entries.get(article_id, {})
            if len(matches) > 1:
                raise UploadError(f"Multiple remote documents match {path.name}.")
            document = matches[0] if matches else None
            if document and (
                document.state == types.DocumentState.STATE_ACTIVE
                or (
                    record.get("status") == "indexed"
                    and document.name == record.get("document")
                    and document.state is None
                )
            ):
                entries[article_id] = {
                    "file": path.name, "status": "indexed",
                    "document": _document_name(document.name, store),
                }
                _save_state(state_path, state)
                skipped += 1
                logger.info("Skipped confirmed document %s.", path.name)
                continue
            if record.get("status") in ("indexed", "failed") or (document and not record):
                raise UploadError(f"Remote or journal state for {path.name} requires reconciliation.")

            saved_operation = record.get("operation")
            if saved_operation:
                logger.info("Resuming polling for %s.", path.name)
                operation = types.UploadToFileSearchStoreOperation(name=saved_operation)
            elif record:
                raise UploadError(f"Previous upload of {path.name} is unresolved without an operation ID.")
            else:
                # Record intent before the SDK call. An ambiguous submit must not trigger another upload.
                record = entries[article_id] = {"file": path.name, "status": "submitting"}
                _save_state(state_path, state)
                logger.info("Submitting %s.", path.name)
                operation = upload_document(client, store, article_id, path)
                sent += 1
                record.update(status="pending", operation=operation.name)
                _save_state(state_path, state)
            try:
                name = _wait_for_indexing(client, store, operation)
            except IndexingFailed:
                record["status"] = "failed"
                _save_state(state_path, state)
                failed += 1
                raise
            record.update(status="indexed", document=name)
            _save_state(state_path, state)
            indexed += 1
            logger.info("Indexed %s as %s.", path.name, name)

        documents = _list_documents(client, store)
        for article_id, path in articles.items():
            expected = entries[article_id]["document"]
            matches = [doc for doc in documents if doc.display_name == path.name]
            if len(matches) != 1 or matches[0].name != expected:
                raise UploadError(f"Final store listing could not verify {path.name}.")
            if matches[0].state not in (None, types.DocumentState.STATE_ACTIVE):
                raise UploadError(f"Final store listing reports an unconfirmed state for {path.name}.")
        logger.info("Total store documents: %d.", len(documents))
        if YOUTUBE_ARTICLE_ID in articles:
            logger.info("Verified the YouTube guide in the store.")
    finally:
        lock.unlink()
        logger.info(
            "Selected: %d | Uploads accepted: %d | Indexed: %d | Indexing failures: %d | Skipped: %d | Elapsed: %.1fs",
            len(articles), sent, indexed, failed, skipped, monotonic() - started,
        )
        logger.info("Actual indexed chunk count is not exposed by this API response.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or explicitly upload local Markdown to the configured store.")
    parser.add_argument("--upload", action="store_true", help="Allow upload and indexing, which may incur charges.")
    parser.add_argument("--article-id", help="Select one article, useful for a pilot upload.")
    parser.add_argument("--preflight-article-id", help="Check one Article ID against the Store without uploading.")
    args = parser.parse_args(argv)
    if args.preflight_article_id is not None:
        if args.upload or args.article_id is not None:
            parser.error("--preflight-article-id cannot be combined with --upload or --article-id.")
        if not re.fullmatch(r"[1-9][0-9]*", args.preflight_article_id):
            parser.error("--preflight-article-id requires one positive Article ID.")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    for name in ("google.genai", "httpx2", "httpcore2"):
        logging.getLogger(name).setLevel(logging.CRITICAL)

    try:
        load_dotenv(ENV_PATH, override=False, interpolate=False)
        key = os.getenv("GEMINI_API_KEY", "").strip()
        store = os.getenv(STORE_ENV_VAR, "").strip()
        if not key or not re.fullmatch(r"fileSearchStores/[a-z0-9-]+", store):
            raise UploadError("Set GEMINI_API_KEY and the existing GEMINI_FILE_SEARCH_STORE in the environment.")
        articles = None if args.preflight_article_id else local_articles()
        if articles is not None:
            logger.info("Total local Markdown files: %d.", len(articles))
        if args.article_id:
            if args.article_id not in articles:
                raise UploadError("The requested article ID has no valid local Markdown file.")
            articles = {args.article_id: articles[args.article_id]}

        with genai.Client(
            api_key=key,
            vertexai=False,
            http_options=types.HttpOptions(
                api_version=API_VERSION, timeout=30_000,
                retry_options=types.HttpRetryOptions(attempts=1),
                client_args={"event_hooks": {"response": [_stop_if_transfer_is_ambiguous]}},
            ),
        ) as client:
            remote_store = _read(lambda: client.file_search_stores.get(name=store))
            if args.preflight_article_id:
                if remote_store.name != store:
                    raise UploadError("Gemini did not confirm the configured store.")
                matches = _article_matches(client, store, args.preflight_article_id)
                print(json.dumps({
                    "store": store, "article_id": args.preflight_article_id,
                    "status": "conflict" if matches else "clear", "matches": matches,
                }, ensure_ascii=False))
                return 2 if matches else 0
            if args.upload:
                upload_articles(client, store, articles)
            else:
                documents = _list_documents(client, store)
                logger.info("Read-only check. Selected local files: %d | Total store documents: %d.", len(articles), len(documents))
        return 0
    except UploadError as error:
        logger.error("%s", error)
    except errors.APIError as error:
        message = (error.message or "").casefold()
        if error.code == 402 or any(word in message for word in ("billing", "paid tier", "payment")):
            logger.error("Gemini reported a billing requirement (HTTP %s).", error.code)
        else:
            logger.error("Gemini request failed (HTTP %s). No automatic upload retry.", error.code)
    except (OSError, RequestError, ValueError, KeyError) as error:
        logger.error("Uploader stopped (%s). Check local configuration or resume the journal.", type(error).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
