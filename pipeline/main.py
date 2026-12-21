import argparse
import json
import logging
import os
import re
import sys
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from httpx2 import RequestError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "pipeline"

from .converter import save_article
from .delta_sync import pending_record, sync_lock, synchronize
from .scraper import ScraperError, fetch_article, fetch_articles
from .setup_gemini import API_VERSION, ENV_PATH, STORE_ENV_VAR, SetupError, _store_name
from .state_manager import SYNC_STATE_PATH, UPLOAD_MAPPING_PATH, StateError, detect_changes, load_state, save_state
from .uploader import UploadError, YOUTUBE_ARTICLE_ID, _stop_if_transfer_is_ambiguous


LOG_DIR = Path(__file__).resolve().parent / "logs"
DEFAULT_SCRAPE_LIMIT = 31
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncScope:
    scrape_limit: int
    article_ids: tuple[str, ...]
    mutation_limit: int
    automatic: bool = False

    @classmethod
    def from_environment(cls):
        try:
            scrape_limit = int(os.getenv("SYNC_SCRAPE_LIMIT", str(DEFAULT_SCRAPE_LIMIT)))
            mutation_limit = int(os.getenv("SYNC_MAX_MUTATING_ARTICLES", "0"))
        except ValueError:
            raise StateError("Sync limits must be integers.") from None
        raw_ids = os.getenv("SYNC_ARTICLE_IDS", "").strip()
        ids = tuple(part.strip() for part in raw_ids.split(",")) if raw_ids else ()
        if any(not re.fullmatch(r"[1-9][0-9]*", article_id) for article_id in ids):
            raise StateError("SYNC_ARTICLE_IDS must contain comma-separated positive Article IDs.")
        if len(ids) != len(set(ids)):
            raise StateError("SYNC_ARTICLE_IDS must not contain duplicates.")
        if scrape_limit < 1 or not 0 <= mutation_limit <= scrape_limit or len(ids) > scrape_limit:
            raise StateError("Invalid sync scope: IDs and mutation limit must fit within the positive scrape limit.")
        automatic = os.getenv("SYNC_AUTO_ENABLED", "0")
        if automatic not in ("0", "1") or (automatic == "1" and ids):
            raise StateError("Set SYNC_AUTO_ENABLED to 0 or 1; automatic mode requires an empty Article ID list.")
        return cls(scrape_limit, ids, mutation_limit, automatic == "1")


def _scrape_scope(scope: SyncScope) -> list[dict]:
    if scope.article_ids:
        return [fetch_article(int(article_id)) for article_id in scope.article_ids]

    # Reserve one position for the required guide and avoid an unbounded Zendesk crawl.
    list_limit = scope.scrape_limit - 1
    articles = fetch_articles(limit=list_limit) if list_limit else []
    article_ids = {str(article["id"]) for article in articles}
    if len(articles) != list_limit or len(article_ids) != len(articles):
        raise StateError("Scrape returned too few articles or duplicate IDs.")
    if YOUTUBE_ARTICLE_ID not in article_ids:
        articles.append(fetch_article(int(YOUTUBE_ARTICLE_ID)))
    return articles


def _automatic_plan(changes: dict, state: dict, pending: dict | None, limit: int):
    """Keep previously deferred IDs ahead of fresh work, even if temporarily out of scope."""
    queued = state.get("deferred_ids", [])
    if (
        not isinstance(queued, list)
        or any(not isinstance(item, str) or not re.fullmatch(r"[1-9][0-9]*", item) for item in queued)
        or len(set(queued)) != len(queued)
    ):
        raise StateError("Invalid deferred synchronization queue.")
    eligible = {key for key, change in changes.items() if change["status"] in ("NEW", "UPDATED")}
    pending_id = pending["article_id"] if pending else None
    queue = [key for key in queued if key not in changes or key in eligible]
    queue.extend(sorted(eligible - set(queue), key=int))
    if pending_id in queue:
        queue.remove(pending_id)
    selected = [key for key in queue if key in eligible][:max(0, limit - int(pending is not None))]
    # Rotate attempted work behind waiting IDs. Successful entries drop out at the next classification.
    next_queue = [key for key in queue if key not in selected] + selected
    targets = {key: changes[key] for key in selected}
    return targets, next_queue, len(eligible - set(selected) - {pending_id})


def _sync_batch(dry_run: bool, counts: dict) -> None:
    load_dotenv(ENV_PATH, interpolate=False)
    scope = SyncScope.from_environment()
    logger.info("Scope: scrape_limit=%d selected_ids=%d mutation_limit=%d automatic=%s.",
                scope.scrape_limit, len(scope.article_ids), scope.mutation_limit, scope.automatic)
    articles = _scrape_scope(scope)
    counts["scraped"] = len(articles)
    with TemporaryDirectory(prefix="doc-sync-stage-") as directory:
        staged = Path(directory)
        for article in articles:
            try:
                save_article(article, staged)
            except (OSError, ValueError) as error:
                raise StateError(f"Could not stage article {article['id']} ({type(error).__name__}).") from error

        with (nullcontext() if dry_run else sync_lock(SYNC_STATE_PATH)):
            state = load_state(SYNC_STATE_PATH, UPLOAD_MAPPING_PATH)
            pending = pending_record(state)
            counts["pending"] = int(pending is not None)
            changes = detect_changes(staged, state)
            for change in changes.values():
                counts[change["status"]] += 1
            pending_id = pending["article_id"] if pending else None
            scoped_changes = (
                {article_id: changes[article_id] for article_id in scope.article_ids}
                if scope.article_ids else changes
            )
            if scope.automatic:
                targets, queue, counts["deferred"] = _automatic_plan(changes, state, pending, scope.mutation_limit)
                mutating_ids = set(targets)
                if pending:
                    mutating_ids.add(pending_id)
            else:
                targets = {
                    article_id: scoped_changes[article_id] for article_id in scope.article_ids
                    if scoped_changes[article_id]["status"] in ("NEW", "UPDATED")
                }
                mutating_ids = set(targets)
                if pending_id in scope.article_ids:
                    mutating_ids.add(pending_id)
            counts["eligible_writes"] = len(mutating_ids)
            blocker = None
            if pending and pending.get("retain_previous"):
                blocker = "Pending legacy migration requires separate reconciliation."
            elif pending_id is not None and pending_id not in scope.article_ids and not scope.automatic:
                blocker = "Pending operation is outside the explicit Article ID list."
            elif not scope.automatic and not scope.article_ids and (counts["NEW"] or counts["UPDATED"]):
                blocker = "Discovery runs require explicit Article IDs before any Gemini writes."
            elif len(mutating_ids) > scope.mutation_limit:
                blocker = "Planned mutating IDs exceed SYNC_MAX_MUTATING_ARTICLES."
            skip_unchanged = sum(
                change["status"] == "UNCHANGED" and article_id not in mutating_ids
                for article_id, change in scoped_changes.items()
            )
            logger.info(
                "Plan status=%s planned_added=%d planned_updated=%d planned_skipped=%d "
                "baseline_pending=%d planned_resume=%d deferred=%d.",
                "blocked" if blocker else "ready",
                sum(key != pending_id and change["status"] == "NEW" for key, change in targets.items()),
                sum(key != pending_id and change["status"] == "UPDATED" for key, change in targets.items()),
                skip_unchanged, counts["BASELINE_REQUIRED"], int(pending_id in mutating_ids), counts["deferred"],
            )
            if dry_run:
                for article in articles:
                    article_id = str(article["id"])
                    if changes[article_id]["status"] == "NEW":
                        title = " ".join(article["title"].split())
                        logger.info(
                            "Dry-run NEW article_id=%s title=%s",
                            article_id, json.dumps(title, ensure_ascii=False),
                        )
                if blocker:
                    logger.info("Live plan blocked: %s", blocker)
                return
            if blocker:
                raise StateError(blocker)
            counts["skipped"] = skip_unchanged
            if scope.automatic and scope.mutation_limit and queue != state.get("deferred_ids", []):
                state["deferred_ids"] = queue
                save_state(SYNC_STATE_PATH, state)
            if not mutating_ids:
                return

            store = _store_name(os.getenv(STORE_ENV_VAR))
            if state["store"] not in (None, store):
                raise StateError("Configured Gemini store does not match synchronization state.")
            key = os.getenv("GEMINI_API_KEY", "").strip()
            if not key:
                raise StateError("GEMINI_API_KEY is missing.")
            state["store"] = store
            try:
                with genai.Client(
                    api_key=key, vertexai=False,
                    http_options=types.HttpOptions(
                        api_version=API_VERSION, timeout=30_000,
                        retry_options=types.HttpRetryOptions(attempts=1),
                        client_args={"event_hooks": {"response": [_stop_if_transfer_is_ambiguous]}},
                    ),
                ) as client:
                    synchronize(client, state, SYNC_STATE_PATH, staged, targets, counts)
            finally:
                counts["pending"] = int(state.get("pending") is not None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one OptiSigns synchronization job.")
    parser.add_argument("--dry-run", action="store_true", help="Build a local plan without contacting Gemini.")
    args = parser.parse_args(argv)
    run_id = uuid4().hex[:12]
    started = datetime.now(timezone.utc)
    timer = monotonic()
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_path = LOG_DIR / f"{started:%Y%m%dT%H%M%SZ}-{run_id}.log"
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
    except OSError as error:
        print(f"Could not open the run log ({type(error).__name__}).", file=sys.stderr)
        return 1

    root = logging.getLogger()
    previous_level = root.level
    handlers = (logging.StreamHandler(), file_handler)
    for handler in handlers:
        handler.setFormatter(logging.Formatter(f"%(levelname)s run={run_id} %(message)s"))
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    noisy_loggers = [logging.getLogger(name) for name in ("google.genai", "httpx2", "httpcore2")]
    previous_levels = [item.level for item in noisy_loggers]
    for item in noisy_loggers:
        item.setLevel(logging.CRITICAL)

    counts = dict.fromkeys((
        "scraped", "NEW", "UPDATED", "UNCHANGED", "BASELINE_REQUIRED",
        "added", "updated", "skipped", "failed", "pending", "eligible_writes", "deferred",
    ), 0)
    outcome = 1
    logger.info("Start=%s dry_run=%s log=%s.", started.isoformat(), args.dry_run, log_path.name)
    try:
        _sync_batch(args.dry_run, counts)
        outcome = 0
    except errors.APIError as error:
        logger.error("Gemini API request failed with HTTP %s.", error.code)
    except RequestError as error:
        logger.error("Gemini transport failed (%s).", type(error).__name__)
    except (ScraperError, StateError, SetupError, UploadError) as error:
        logger.error("Run stopped: %s", error)
    except (OSError, ValueError, KeyError) as error:
        logger.error("Run stopped (%s). Check local files and journal before resuming.", type(error).__name__)
    finally:
        counts["failed"] = int(outcome != 0)
        logger.info(
            "Summary scraped=%(scraped)d NEW=%(NEW)d UPDATED=%(UPDATED)d UNCHANGED=%(UNCHANGED)d "
            "BASELINE_REQUIRED=%(BASELINE_REQUIRED)d added=%(added)d updated=%(updated)d "
            "skipped=%(skipped)d failed=%(failed)d pending=%(pending)d eligible_writes=%(eligible_writes)d "
            "deferred=%(deferred)d baseline_pending=%(BASELINE_REQUIRED)d.", counts,
        )
        logger.info("End=%s duration=%.2fs exit=%d.", datetime.now(timezone.utc).isoformat(), monotonic() - timer, outcome)
        for handler in handlers:
            root.removeHandler(handler)
            handler.close()
        root.setLevel(previous_level)
        for item, level in zip(noisy_loggers, previous_levels):
            item.setLevel(level)
    return outcome


if __name__ == "__main__":
    raise SystemExit(main())
