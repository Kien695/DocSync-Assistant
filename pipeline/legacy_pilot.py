"""Rebaseline one approved legacy article while retaining its previous document."""
import argparse
import json
import logging
import os
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from httpx2 import RequestError

from .delta_sync import _finish_pending, pending_record, sync_lock, synchronize
from .setup_gemini import API_VERSION, ENV_PATH, STORE_ENV_VAR, _store_name
from .state_manager import (
    ARTICLES_DIR, SYNC_STATE_PATH, UPLOAD_MAPPING_PATH, StateError, load_state, markdown_sha256,
)
from .uploader import UploadError, _list_documents, _read


ARTICLE_ID = "53095698149011"
BUDGET_USD = 0.002
ACTIVE = types.DocumentState.STATE_ACTIVE


def estimate_cost(tokens: int) -> float:
    overlap_count = ceil(max(0, tokens - 500) / 400)
    return (tokens + overlap_count * 100) * 0.15 / 1_000_000


def run_pilot(client, store: str, state_path: Path, mapping_path: Path, articles_dir: Path) -> dict:
    filename = f"article-{ARTICLE_ID}.md"
    backup = state_path.parent / f"before-legacy-{ARTICLE_ID}"
    started = monotonic()
    with sync_lock(state_path), TemporaryDirectory(prefix="doc-sync-legacy-") as temporary:
        state = load_state(state_path, mapping_path)
        if state["store"] != store:
            raise UploadError("Configured store differs from the upload mapping.")
        previous = state["articles"][ARTICLE_ID]
        pending = pending_record(state)
        if pending and (pending["article_id"] != ARTICLE_ID or not pending.get("retain_previous")):
            raise UploadError("Another upload is pending; reconcile it before running the pilot.")
        if not pending and (previous["sha256"] or backup.exists()):
            raise UploadError("Pilot already completed or a previous attempt requires reconciliation.")

        if pending:
            # Resume by operation ID or a confirmed remote document, never by submitting again.
            payload = (backup / filename).read_bytes()
            digest = pending["sha256"]
        else:
            payload = (articles_dir / filename).read_bytes()
            digest = None
        source = Path(temporary) / filename
        source.write_bytes(payload)
        actual_digest = markdown_sha256(source)
        if digest and digest != actual_digest:
            raise UploadError("Saved payload does not match the pending digest.")
        digest = actual_digest
        count = len(payload.decode("utf-8"))
        estimate = [estimate_cost(ceil(count / ratio)) for ratio in (5, 3)]
        conservative_cost = estimate_cost(len(payload))
        if conservative_cost > BUDGET_USD or not payload:
            raise UploadError("Pilot payload is empty or its conservative estimate exceeds the budget.")

        old_id = previous["document"]
        document = _read(lambda: client.file_search_stores.documents.get(name=old_id))
        if document.name != old_id or document.state != ACTIVE or document.display_name != filename:
            raise UploadError("The mapped legacy document is not confirmed ACTIVE with the expected filename.")
        print(f"Pilot preflight: bytes={len(payload)} sha256={digest} estimated_usd={estimate} "
              f"conservative_usd={conservative_cost:.8f}", flush=True)
        if pending:
            if pending["stage"] == "failed":
                raise UploadError("The pilot reached a terminal indexing failure. Keep the journal for review.")
            _finish_pending(client, state, state_path)
        else:
            backup.mkdir()
            for path in (state_path, mapping_path):
                (backup / path.name).write_bytes(path.read_bytes())
            (backup / filename).write_bytes(payload)
            synchronize(
                client, state, state_path, source.parent,
                {ARTICLE_ID: {"file": filename, "sha256": digest, "status": "BASELINE_REQUIRED"}},
                {"added": 0, "updated": 0}, retain_previous=True,
            )

        current = load_state(state_path, mapping_path)["articles"][ARTICLE_ID]
        documents = _list_documents(client, store)
        active = {item.name for item in documents if item.state == ACTIVE}
        if not {old_id, current["document"]} <= active or current["sha256"] != digest:
            raise UploadError("Could not verify the committed baseline and both ACTIVE documents.")
        return {
            "article_id": ARTICLE_ID,
            "old_document": old_id,
            "new_document": current["document"],
            "sha256": digest,
            "payload_bytes": len(payload),
            "planned_indexing_usd": estimate,
            "conservative_estimate_usd": conservative_cost,
            "active_documents": len(active),
            "total_documents": len(documents),
            "active_versions_of_pilot": sum(
                item.state == ACTIVE and (
                    item.display_name == filename or (item.display_name or "").startswith(f"article-{ARTICLE_ID}-")
                ) for item in documents
            ),
            "seconds": round(monotonic() - started, 2),
        }


def _stop_if_transfer_is_ambiguous(response) -> None:
    command = response.request.headers.get("X-Goog-Upload-Command", "")
    if "finalize" in command and not response.headers.get("X-Goog-Upload-Status"):
        # The SDK normally repeats this transfer on the same session if status is absent.
        if response.is_error:
            response.read()
            errors.APIError.raise_for_response(response)
        raise UploadError("Transfer outcome is ambiguous. Reconcile the journal without repeating it.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for name in ("google.genai", "httpx2", "httpcore2"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        load_dotenv(ENV_PATH, interpolate=False)
        key = os.getenv("GEMINI_API_KEY", "").strip()
        store = _store_name(os.getenv(STORE_ENV_VAR))
        if not key:
            raise UploadError("GEMINI_API_KEY is missing.")
        with genai.Client(
            api_key=key, vertexai=False,
            http_options=types.HttpOptions(
                api_version=API_VERSION, timeout=30_000,
                retry_options=types.HttpRetryOptions(attempts=1),
                client_args={"event_hooks": {"response": [_stop_if_transfer_is_ambiguous]}},
            ),
        ) as client:
            result = run_pilot(client, store, SYNC_STATE_PATH, UPLOAD_MAPPING_PATH, ARTICLES_DIR)
        print(json.dumps(result, indent=2))
    except errors.APIError as error:
        logging.error("Gemini HTTP %s. Inspect the journal before any further action.", error.code)
        return 1
    except (RequestError, OSError, StateError, UploadError, ValueError, RuntimeError, KeyError) as error:
        logging.error("Pilot stopped (%s). Inspect the journal before any further action.", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
