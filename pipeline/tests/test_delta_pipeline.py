import hashlib
import json

import pytest
from google import genai
from httpx2 import MockTransport, Response

from pipeline import main as job
from pipeline import uploader
from pipeline.converter import save_article
from pipeline.scraper import ScraperError
from pipeline.state_manager import load_state, markdown_sha256, save_state


STORE = "fileSearchStores/test-store"
YOUTUBE_ID = int(uploader.YOUTUBE_ARTICLE_ID)


def article(article_id, message="original"):
    return {
        "id": article_id, "title": f"Guide {article_id}",
        "html_url": f"https://example.test/articles/{article_id}",
        "updated_at": "2026-12-20T00:00:00Z", "body": f"<p>{message}</p>",
    }


class GeminiTransport:
    def __init__(self):
        self.documents = {}
        self.document_pages = None
        self.requested_pages = []
        self.calls = []
        self.config = {}
        self.upload_error = False
        self.lose_finalize_status = False
        self.fail_article = None
        self.index_error = False
        self.delete_error = False
        self.delete_response_lost = False
        self.interrupt_poll = False

    def __call__(self, request):
        path = request.url.path
        self.calls.append((request.method, path))
        collection = "/v1beta/" + STORE
        if request.method == "GET":
            if path == collection:
                return Response(200, json={"name": STORE})
            if path == collection + "/documents":
                token = request.url.params.get("pageToken")
                self.requested_pages.append(token)
                if self.document_pages is not None:
                    page = self.document_pages[token]
                    return self.error(page) if isinstance(page, int) else Response(200, json=page)
                return Response(200, json={"documents": list(self.documents.values())})
            if path.startswith(collection + "/documents/"):
                document = self.documents.get(path.removeprefix("/v1beta/"))
                return Response(200, json=document) if document else self.error(404)
            if path == collection + "/upload/operations/test-operation":
                if self.interrupt_poll:
                    raise OSError("simulated interruption during polling")
                if self.index_error:
                    return Response(200, json={"done": True, "error": {"code": 13}})
                article_id = self.config["customMetadata"][0]["string_value"]
                name = f"{STORE}/documents/new-{article_id}"
                if name in self.documents:
                    name += "-replacement"
                self.documents[name] = {
                    "name": name, "state": "STATE_ACTIVE", "displayName": self.config["displayName"],
                    "customMetadata": self.config["customMetadata"],
                }
                return Response(200, json={"done": True, "response": {"documentName": name}})
        if request.method == "POST" and path == "/upload" + collection + ":uploadToFileSearchStore":
            self.config = json.loads(request.read())
            return Response(200, headers={"X-Goog-Upload-URL": "https://generativelanguage.googleapis.com/transfer"})
        if request.method == "POST" and path == "/transfer":
            if self.upload_error or self.config["customMetadata"][0]["string_value"] == self.fail_article:
                return self.error(503, {"X-Goog-Upload-Status": "final"})
            article_id, digest = [item["string_value"] for item in self.config["customMetadata"]]
            assert f"Article ID: {article_id}".encode() in request.read()
            assert digest == hashlib.sha256(request.read()).hexdigest()
            if self.lose_finalize_status:
                name = f"{STORE}/documents/new-{article_id}"
                self.documents[name] = {
                    "name": name, "state": "STATE_ACTIVE", "displayName": self.config["displayName"],
                    "customMetadata": self.config["customMetadata"],
                }
                return Response(200, json={})
            return Response(200, headers={"X-Goog-Upload-Status": "final"}, json={
                "name": STORE + "/upload/operations/test-operation",
            })
        if request.method == "DELETE" and path.startswith(collection + "/documents/"):
            assert request.url.params["force"].lower() == "true"
            name = path.removeprefix("/v1beta/")
            if self.delete_error:
                return self.error(503)
            if name not in self.documents:
                return self.error(404)
            del self.documents[name]
            if self.delete_response_lost:
                raise OSError("simulated lost deletion response")
            return Response(200, json={})
        raise AssertionError((request.method, path))

    @staticmethod
    def error(status, headers=None):
        return Response(status, headers=headers, json={"error": {"code": status, "message": "mock error"}})

    @property
    def submissions(self):
        return sum(path.endswith(":uploadToFileSearchStore") for method, path in self.calls if method == "POST")


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    state_path = tmp_path / "sync-state.json"
    mapping_path = tmp_path / "upload-map.json"
    monkeypatch.setattr(job, "SYNC_STATE_PATH", state_path)
    monkeypatch.setattr(job, "UPLOAD_MAPPING_PATH", mapping_path)
    monkeypatch.setattr(job, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(job, "ENV_PATH", tmp_path / "missing.env")
    monkeypatch.setattr(uploader, "ENV_PATH", tmp_path / "missing.env")
    monkeypatch.setattr(job, "DEFAULT_SCRAPE_LIMIT", 3)
    monkeypatch.setenv("SYNC_SCRAPE_LIMIT", "3")
    monkeypatch.setenv("SYNC_ARTICLE_IDS", f"1,{YOUTUBE_ID}")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "2")
    monkeypatch.setenv("GEMINI_FILE_SEARCH_STORE", STORE)
    monkeypatch.setenv("GEMINI_API_KEY", "mock-only-never-log")
    monkeypatch.setattr(uploader, "sleep", lambda _: None)
    transport = GeminiTransport()
    client = genai.Client

    def mock_client(**kwargs):
        options = kwargs["http_options"]
        client_args = {**(options.client_args or {}), "transport": MockTransport(transport)}
        kwargs["http_options"] = options.model_copy(update={"client_args": client_args})
        return client(**kwargs)

    monkeypatch.setattr(job.genai, "Client", mock_client)
    current = [article(1), article(YOUTUBE_ID)]
    monkeypatch.setattr(job, "fetch_articles", lambda *, limit: current.copy())
    monkeypatch.setattr(job, "fetch_article", lambda article_id: next(
        item for item in current if item["id"] == article_id
    ))

    def baseline(skip=()):
        records = {}
        for item in [article(1), article(YOUTUBE_ID), article(99)]:
            if item["id"] in skip:
                continue
            article_id = str(item["id"])
            path = save_article(item, tmp_path / "originals")
            resource = f"{STORE}/documents/old-{article_id}"
            records[article_id] = {
                "file": path.name, "document": resource, "sha256": markdown_sha256(path),
                "last_synced_at": "2026-12-19T00:00:00Z",
            }
            transport.documents[resource] = {
                "name": resource, "state": "STATE_ACTIVE", "displayName": path.name,
            }
        save_state(state_path, {"store": STORE, "articles": records})

    return transport, current, baseline


def test_unchanged_and_missing_from_scrape_are_retained(scenario):
    transport, _, baseline = scenario
    baseline()
    original = job.SYNC_STATE_PATH.read_bytes()
    assert job.main([]) == 0
    assert transport.calls == []
    assert job.SYNC_STATE_PATH.read_bytes() == original
    assert f"{STORE}/documents/old-99" in transport.documents
    log = next(job.LOG_DIR.glob("*.log")).read_text(encoding="utf-8")
    assert "added=0 updated=0 skipped=2 failed=0" in log


def test_new_and_idempotent_rerun(scenario):
    transport, _, baseline = scenario
    baseline(skip=(1,))
    assert job.main([]) == job.main([]) == 0
    assert transport.submissions == 1
    assert not any(method == "DELETE" for method, _ in transport.calls)
    assert load_state(job.SYNC_STATE_PATH)["articles"]["1"]["document"].endswith("/new-1")


@pytest.mark.parametrize(
    ("display_name", "metadata", "state", "reasons"),
    [
        ("renamed.md", "1", "STATE_ACTIVE", ["article_id_metadata"]),
        ("article-1.md", None, "STATE_ACTIVE", ["legacy_filename"]),
        (f"article-1-{'a' * 64}.md", None, "STATE_ACTIVE", ["versioned_filename"]),
        ("article-1.md", "1", "STATE_PENDING", ["article_id_metadata", "legacy_filename"]),
        (f"article-10-{'a' * 64}.md", "10", "STATE_ACTIVE", []),
    ],
    ids=["metadata", "legacy-name", "different-digest", "pending", "no-match"],
)
def test_read_only_article_preflight(scenario, capsys, display_name, metadata, state, reasons):
    transport, _, baseline = scenario
    baseline(skip=(1,))
    before = job.SYNC_STATE_PATH.read_bytes()
    resource = f"{STORE}/documents/candidate"
    document = {"name": resource, "displayName": display_name, "state": state}
    if metadata:
        document["customMetadata"] = [{"key": "article_id", "stringValue": metadata}]
    transport.document_pages = {
        None: {"documents": [], "nextPageToken": "middle"},
        "middle": {"documents": [], "nextPageToken": "last"},
        "last": {"documents": [document]},
    }
    assert uploader.main(["--preflight-article-id", "1"]) == (2 if reasons else 0)
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "store": STORE, "article_id": "1", "status": "conflict" if reasons else "clear",
        "matches": [{
            "document_id": resource, "display_name": display_name, "state": state, "reasons": reasons,
        }] if reasons else [],
    }
    assert transport.requested_pages == [None, "middle", "last"]
    assert all(method == "GET" for method, _ in transport.calls)
    assert job.SYNC_STATE_PATH.read_bytes() == before
    assert not job.UPLOAD_MAPPING_PATH.exists()


def test_preflight_reports_multiple_matches_and_live_refuses_to_submit(scenario, capsys):
    transport, _, baseline = scenario
    baseline(skip=(1,))
    state_before = job.SYNC_STATE_PATH.read_bytes()
    resources = [f"{STORE}/documents/first", f"{STORE}/documents/second"]
    transport.document_pages = {
        None: {"documents": [{
            "name": resources[0], "displayName": "article-1.md", "state": "STATE_ACTIVE",
        }], "nextPageToken": "last"},
        "last": {"documents": [{
            "name": resources[1], "displayName": f"article-1-{'a' * 64}.md", "state": "STATE_PENDING",
        }]},
    }
    assert uploader.main(["--preflight-article-id", "1"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert [match["document_id"] for match in result["matches"]] == resources
    assert job.main([]) == 1
    assert transport.requested_pages == [None, "last", None, "last"]
    assert all(method == "GET" for method, _ in transport.calls)
    assert job.SYNC_STATE_PATH.read_bytes() == state_before


@pytest.mark.parametrize("last_page", [503, {"nextPageToken": "last"}], ids=["api-error", "repeated-token"])
def test_incomplete_inventory_fails_closed(scenario, capsys, last_page):
    transport, _, baseline = scenario
    baseline(skip=(1,))
    before = job.SYNC_STATE_PATH.read_bytes()
    transport.document_pages = {
        None: {"documents": [], "nextPageToken": "last"},
        "last": last_page,
    }
    assert uploader.main(["--preflight-article-id", "1"]) == 1
    assert capsys.readouterr().out == ""
    assert job.main([]) == 1
    assert transport.requested_pages.count(None) == 2
    assert transport.requested_pages.count("last") == (6 if last_page == 503 else 2)
    assert all(method == "GET" for method, _ in transport.calls)
    assert job.SYNC_STATE_PATH.read_bytes() == before
    assert not job.UPLOAD_MAPPING_PATH.exists()


def test_live_refuses_to_submit_when_only_match_has_an_older_digest(scenario):
    transport, _, baseline = scenario
    baseline(skip=(1,))
    before = job.SYNC_STATE_PATH.read_bytes()
    resource = f"{STORE}/documents/older"
    transport.documents[resource] = {
        "name": resource, "displayName": f"article-1-{'b' * 64}.md", "state": "STATE_PENDING",
    }
    assert job.main([]) == 1
    assert all(method == "GET" for method, _ in transport.calls)
    assert job.SYNC_STATE_PATH.read_bytes() == before


def test_updated_requires_active_before_deletion(scenario):
    transport, current, baseline = scenario
    baseline()
    legacy = load_state(job.SYNC_STATE_PATH)["articles"]["1"]
    job.UPLOAD_MAPPING_PATH.write_text(json.dumps({"store": STORE, "articles": {
        "1": {"file": legacy["file"], "document": legacy["document"], "status": "indexed"}
    }}), encoding="utf-8")
    upload_mapping = job.UPLOAD_MAPPING_PATH.read_bytes()
    current[0] = article(1, "changed")
    assert job.main([]) == 0
    assert transport.calls.index(("GET", f"/v1beta/{STORE}/documents/new-1")) < transport.calls.index(
        ("DELETE", f"/v1beta/{STORE}/documents/old-1")
    )
    state = load_state(job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH)
    assert state["articles"]["1"]["document"].endswith("/new-1")
    assert "pending" not in state
    assert job.UPLOAD_MAPPING_PATH.read_bytes() == upload_mapping


@pytest.mark.parametrize(
    ("failure", "stage"), [("upload_error", "submitting"), ("index_error", "failed"), ("delete_error", "retiring")]
)
def test_failures_preserve_last_synced_record(scenario, failure, stage):
    transport, current, baseline = scenario
    baseline()
    previous = load_state(job.SYNC_STATE_PATH)["articles"]["1"]
    current[0] = article(1, "changed")
    setattr(transport, failure, True)
    assert job.main([]) == 1
    state = load_state(job.SYNC_STATE_PATH)
    assert state["articles"]["1"] == previous
    assert state["pending"]["stage"] == stage
    assert previous["document"] in transport.documents
    if failure == "upload_error":
        transport.upload_error = False
        assert job.main([]) == 1
        assert transport.submissions == 1
    else:
        setattr(transport, failure, False)
        assert job.main([]) == 0
        assert transport.submissions == (2 if failure == "index_error" else 1)


def test_interrupted_poll_resumes_without_new_upload(scenario):
    transport, current, baseline = scenario
    baseline()
    current[0] = article(1, "changed")
    transport.interrupt_poll = True
    assert job.main([]) == 1
    state = load_state(job.SYNC_STATE_PATH)
    assert state["pending"]["operation"].endswith("/test-operation")
    transport.interrupt_poll = False
    assert job.main([]) == 0
    assert transport.submissions == 1


def test_lost_finalize_status_reconciles_without_repeating_transfer(scenario):
    transport, _, baseline = scenario
    baseline(skip=(1,))
    transport.lose_finalize_status = True
    assert job.main([]) == 1
    journal = load_state(job.SYNC_STATE_PATH)["pending"]
    assert journal["article_id"] == "1" and journal["stage"] == "submitting"
    assert "operation" not in journal
    assert transport.calls.count(("POST", "/transfer")) == 1
    assert job.main([]) == 0
    assert job.main([]) == 0
    assert transport.submissions == 1
    assert transport.calls.count(("POST", "/transfer")) == 1
    state = load_state(job.SYNC_STATE_PATH)
    assert "pending" not in state
    assert state["articles"]["1"]["document"] == f"{STORE}/documents/new-1"


def test_missing_old_document_after_lost_delete_response(scenario):
    transport, current, baseline = scenario
    baseline()
    current[0] = article(1, "changed")
    transport.delete_response_lost = True
    assert job.main([]) == 1
    assert f"{STORE}/documents/old-1" not in transport.documents
    assert load_state(job.SYNC_STATE_PATH)["pending"]["stage"] == "retiring"
    assert job.main([]) == 0
    assert transport.submissions == 1


def test_dry_run_and_logging(scenario):
    transport, current, baseline = scenario
    baseline()
    previous = job.SYNC_STATE_PATH.read_bytes()
    current[0] = article(1, "changed")
    assert job.main(["--dry-run"]) == 0
    assert transport.calls == []
    assert job.SYNC_STATE_PATH.read_bytes() == previous
    log = next(job.LOG_DIR.glob("*.log")).read_text(encoding="utf-8")
    assert "run=" in log and "Start=" in log and "End=" in log
    assert "scraped=2 NEW=0 UPDATED=1 UNCHANGED=1" in log
    assert "Plan status=ready planned_added=0 planned_updated=1 planned_skipped=1 baseline_pending=0" in log
    assert "added=0 updated=0 skipped=0 failed=0 pending=0" in log
    assert "duration=" in log and "exit=0" in log
    assert "mock-only-never-log" not in log


@pytest.mark.parametrize("scrape_error", [True, False])
def test_failed_or_incomplete_scrape_stops_before_upload(scenario, monkeypatch, scrape_error):
    transport, current, baseline = scenario
    baseline()
    previous = job.SYNC_STATE_PATH.read_bytes()
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "")
    if scrape_error:
        def fail(*, limit):
            raise ScraperError("second page failed")
        monkeypatch.setattr(job, "fetch_articles", fail)
    else:
        current.pop()
    assert job.main([]) == 1
    assert transport.calls == []
    assert job.SYNC_STATE_PATH.read_bytes() == previous
    log = next(job.LOG_DIR.glob("*.log")).read_text(encoding="utf-8")
    assert "failed=1" in log and "exit=1" in log


@pytest.mark.parametrize("status", ["UNCHANGED", "NEW", "UPDATED"])
@pytest.mark.parametrize("automatic", [False, True], ids=["explicit", "automatic"])
def test_thirty_legacy_articles_do_not_block_eligible_deltas(scenario, monkeypatch, status, automatic):
    transport, current, baseline = scenario
    baseline(skip=(YOUTUBE_ID,) if status == "NEW" else ())
    legacy_ids = [str(key) for key in range(1, 31)]
    current[:] = [article(int(key)) for key in legacy_ids] + [
        article(YOUTUBE_ID, "changed" if status == "UPDATED" else "original"),
    ]
    mapping = {}
    state = load_state(job.SYNC_STATE_PATH)
    old_document = f"{STORE}/documents/old-{YOUTUBE_ID}"
    for key in legacy_ids:
        name = f"{STORE}/documents/legacy-{key}"
        filename = f"article-{key}.md"
        mapping[key] = {"file": filename, "document": name, "status": "indexed", "source": "legacy"}
        transport.documents[name] = {"name": name, "state": "STATE_ACTIVE", "displayName": filename}
        if int(key) % 2:
            state["articles"][key] = {
                "file": filename, "document": name, "sha256": None, "last_synced_at": None, "source": "legacy",
            }
    save_state(job.SYNC_STATE_PATH, state)
    job.UPLOAD_MAPPING_PATH.write_text(json.dumps({"store": STORE, "articles": mapping}), encoding="utf-8")
    mapping_bytes = job.UPLOAD_MAPPING_PATH.read_bytes()
    previous = job.SYNC_STATE_PATH.read_bytes()
    merged = load_state(job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH)
    remote_before = {name: record.copy() for name, record in transport.documents.items()}
    monkeypatch.setenv("SYNC_SCRAPE_LIMIT", "31")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "1")
    monkeypatch.setenv("SYNC_AUTO_ENABLED", str(int(automatic)))
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "" if automatic else ",".join([*legacy_ids, str(YOUTUBE_ID)]))
    monkeypatch.setattr(job, "fetch_articles", lambda *, limit: current[:-1])

    assert job.main(["--dry-run"]) == 0
    assert transport.calls == []
    assert job.SYNC_STATE_PATH.read_bytes() == previous
    dry_log = next(job.LOG_DIR.glob("*.log")).read_text(encoding="utf-8")
    added, updated, skipped = (int(status == value) for value in ("NEW", "UPDATED", "UNCHANGED"))
    assert f"scraped=31 NEW={added} UPDATED={updated} UNCHANGED={skipped} BASELINE_REQUIRED=30" in dry_log
    assert (
        f"Plan status=ready planned_added={added} planned_updated={updated} "
        f"planned_skipped={skipped} baseline_pending=30"
    ) in dry_log
    assert "added=0 updated=0 skipped=0 failed=0" in dry_log

    assert job.main([]) == 0
    assert transport.submissions == added + updated
    deleted = [path for method, path in transport.calls if method == "DELETE"]
    assert deleted == ([f"/v1beta/{old_document}"] if updated else [])
    if skipped:
        assert transport.calls == []
        assert job.SYNC_STATE_PATH.read_bytes() == previous
    else:
        assert transport.config["customMetadata"][0]["string_value"] == str(YOUTUBE_ID)
    assert job.UPLOAD_MAPPING_PATH.read_bytes() == mapping_bytes
    after = load_state(job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH)
    assert "pending" not in after
    for key in legacy_ids:
        name = mapping[key]["document"]
        assert after["articles"][key] == merged["articles"][key]
        assert transport.documents[name] == remote_before[name]
    logs = [path.read_text(encoding="utf-8") for path in job.LOG_DIR.glob("*.log")]
    assert any(f"added={added} updated={updated} skipped={skipped} failed=0" in log for log in logs)

    assert job.main([]) == 0
    assert transport.submissions == added + updated
    assert any(
        "scraped=31 NEW=0 UPDATED=0 UNCHANGED=1 BASELINE_REQUIRED=30 added=0 updated=0 skipped=1 failed=0" in
        path.read_text(encoding="utf-8") for path in job.LOG_DIR.glob("*.log")
    )


def test_delta_writer_protects_unverified_document_even_if_selected(scenario, tmp_path):
    from pipeline.delta_sync import synchronize

    transport, _, baseline = scenario
    baseline()
    state = load_state(job.SYNC_STATE_PATH)
    state["articles"]["1"].update(sha256=None, last_synced_at=None)
    save_state(job.SYNC_STATE_PATH, state)
    before = job.SYNC_STATE_PATH.read_bytes()
    staged = save_article(article(1, "changed"), tmp_path)
    changes = {"1": {"file": staged.name, "sha256": markdown_sha256(staged), "status": "UPDATED"}}
    counts = {"added": 0, "updated": 0}
    with genai.Client(api_key="mock", http_options=uploader.types.HttpOptions(api_version="v1beta")) as client:
        synchronize(client, state, job.SYNC_STATE_PATH, tmp_path, changes, counts)
    assert counts == {"added": 0, "updated": 0}
    assert transport.calls == [("GET", f"/v1beta/{STORE}")]
    assert job.SYNC_STATE_PATH.read_bytes() == before


def test_default_discovery_is_bounded_and_cannot_write(scenario, monkeypatch):
    transport, current, baseline = scenario
    baseline(skip=(1,))
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "")
    monkeypatch.delenv("SYNC_MAX_MUTATING_ARTICLES")
    list_limits = []

    def list_articles(*, limit):
        list_limits.append(limit)
        return current.copy()

    monkeypatch.setattr(job, "fetch_articles", list_articles)
    assert job.main(["--dry-run"]) == 0
    assert job.main([]) == 1
    assert list_limits == [2, 2]
    assert transport.calls == []


def test_blocked_discovery_dry_run_logs_only_new_article_ids_and_titles(scenario, monkeypatch):
    transport, current, baseline = scenario
    baseline(skip=(1,))
    current[0]["title"] = 'Hướng dẫn "mới"\nDocSync'
    current[1:1] = [article(2), article(30), article(99, "updated")]
    legacy = {"file": "article-30.md", "document": f"{STORE}/documents/legacy-30", "status": "indexed"}
    job.UPLOAD_MAPPING_PATH.write_text(json.dumps({"store": STORE, "articles": {"30": legacy}}), encoding="utf-8")
    previous = job.SYNC_STATE_PATH.read_bytes()
    mapping = job.UPLOAD_MAPPING_PATH.read_bytes()
    monkeypatch.setenv("SYNC_SCRAPE_LIMIT", "5")
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "")
    monkeypatch.setenv("SYNC_AUTO_ENABLED", "0")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "0")
    monkeypatch.setattr(job, "fetch_articles", lambda *, limit: current[:-1])

    assert job.main(["--dry-run"]) == 0
    assert transport.calls == []
    assert job.SYNC_STATE_PATH.read_bytes() == previous
    assert job.UPLOAD_MAPPING_PATH.read_bytes() == mapping
    log = next(job.LOG_DIR.glob("*.log")).read_text(encoding="utf-8")
    assert "Plan status=blocked" in log
    assert "Live plan blocked: Discovery runs require explicit Article IDs" in log
    assert "scraped=5 NEW=2 UPDATED=1 UNCHANGED=1 BASELINE_REQUIRED=1" in log
    entries = [line.split("Dry-run NEW ", 1)[1] for line in log.splitlines() if "Dry-run NEW " in line]
    assert entries == [
        r'article_id=1 title="Hướng dẫn \"mới\" DocSync"',
        'article_id=2 title="Guide 2"',
    ]


def test_exact_scope_can_sync_new_without_touching_unverified_legacy(scenario, monkeypatch):
    transport, _, baseline = scenario
    baseline(skip=(1, YOUTUBE_ID))
    legacy_name = f"{STORE}/documents/legacy"
    job.UPLOAD_MAPPING_PATH.write_text(json.dumps({"store": STORE, "articles": {
        str(YOUTUBE_ID): {"file": f"article-{YOUTUBE_ID}.md", "document": legacy_name, "status": "indexed"}
    }}), encoding="utf-8")
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "1")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "1")
    assert job.main([]) == 0
    assert transport.submissions == 1
    assert not any(method == "DELETE" for method, _ in transport.calls)
    state = load_state(job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH)
    assert state["articles"][str(YOUTUBE_ID)]["document"] == legacy_name
    assert state["articles"][str(YOUTUBE_ID)]["sha256"] is None


def test_explicit_live_pilot_limits_discovery_to_one_allowed_article(scenario, monkeypatch):
    transport, current, baseline = scenario
    baseline()
    pilot_id = 49039295567891
    pilot = article(pilot_id)
    pilot["title"] = "ChromeOS PWA Instructions"
    other_new = [article(key) for key in range(2, 15)]
    legacy = [article(key) for key in range(100, 130)]
    current[1:1] = [pilot, *other_new, *legacy]
    mapping = {}
    for item in legacy:
        key = str(item["id"])
        name = f"{STORE}/documents/legacy-{key}"
        filename = f"article-{key}.md"
        mapping[key] = {"file": filename, "document": name, "status": "indexed"}
        transport.documents[name] = {"name": name, "displayName": filename, "state": "STATE_ACTIVE"}
    job.UPLOAD_MAPPING_PATH.write_text(json.dumps({"store": STORE, "articles": mapping}), encoding="utf-8")
    mapping_before = job.UPLOAD_MAPPING_PATH.read_bytes()
    state_before = job.SYNC_STATE_PATH.read_bytes()
    merged_before = load_state(job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH)
    fetched = []

    def fetch_exact(article_id):
        fetched.append(article_id)
        return next(item for item in current if item["id"] == article_id)

    monkeypatch.setattr(job, "fetch_article", fetch_exact)
    monkeypatch.setattr(job, "fetch_articles", lambda *, limit: current[:-1])
    monkeypatch.setenv("SYNC_SCRAPE_LIMIT", "46")
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "")
    monkeypatch.setenv("SYNC_AUTO_ENABLED", "0")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "0")
    assert job.main(["--dry-run"]) == 0
    discovery_log = next(job.LOG_DIR.glob("*.log")).read_text(encoding="utf-8")
    assert "scraped=46 NEW=14 UPDATED=0 UNCHANGED=2 BASELINE_REQUIRED=30" in discovery_log
    assert transport.calls == []
    fetched.clear()

    monkeypatch.setenv("SYNC_ARTICLE_IDS", str(pilot_id))
    monkeypatch.setenv("SYNC_AUTO_ENABLED", "1")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "1")
    assert job.main([]) == 1
    assert fetched == [] and transport.calls == []
    assert any(
        "automatic mode requires an empty Article ID list" in path.read_text(encoding="utf-8")
        for path in job.LOG_DIR.glob("*.log")
    )

    monkeypatch.setenv("SYNC_AUTO_ENABLED", "0")
    monkeypatch.setenv("SYNC_SCRAPE_LIMIT", "1")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "0")
    assert job.main([]) == 1
    assert fetched == [pilot_id] and transport.calls == []
    assert job.SYNC_STATE_PATH.read_bytes() == state_before

    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "1")
    assert job.main([]) == 0
    assert fetched == [pilot_id, pilot_id]
    assert transport.submissions == 1
    assert transport.config["customMetadata"][0]["string_value"] == str(pilot_id)
    assert not any(method == "DELETE" for method, _ in transport.calls)
    after = load_state(job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH)
    assert after["articles"].pop(str(pilot_id))["sha256"]
    assert after["articles"] == merged_before["articles"]
    assert job.UPLOAD_MAPPING_PATH.read_bytes() == mapping_before


@pytest.mark.parametrize("cap", ["0", "1"])
def test_mutation_cap_blocks_entire_batch(scenario, monkeypatch, cap):
    transport, _, baseline = scenario
    baseline(skip=(1, YOUTUBE_ID))
    previous = job.SYNC_STATE_PATH.read_bytes()
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", cap)
    assert job.main(["--dry-run"]) == 0
    assert job.main([]) == 1
    assert transport.calls == []
    assert job.SYNC_STATE_PATH.read_bytes() == previous


def test_pending_outside_allowlist_blocks_remote_requests(scenario, monkeypatch):
    transport, current, baseline = scenario
    baseline()
    current[0] = article(1, "changed")
    transport.interrupt_poll = True
    assert job.main([]) == 1
    previous = job.SYNC_STATE_PATH.read_bytes()
    transport.calls.clear()
    monkeypatch.setenv("SYNC_ARTICLE_IDS", str(YOUTUBE_ID))
    assert job.main([]) == 1
    assert transport.calls == []
    assert job.SYNC_STATE_PATH.read_bytes() == previous


def test_pending_version_finishes_without_another_upload_in_same_run(scenario, monkeypatch):
    transport, current, baseline = scenario
    baseline()
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "1")
    current[0] = article(1, "approved version")
    transport.interrupt_poll = True
    assert job.main([]) == 1
    before = load_state(job.SYNC_STATE_PATH)["pending"]["sha256"]
    current[0] = article(1, "source changed again")
    transport.interrupt_poll = False
    assert job.main([]) == 0
    assert transport.submissions == 1
    assert load_state(job.SYNC_STATE_PATH)["articles"]["1"]["sha256"] == before



def test_auto_sync_defers_rotates_and_leaves_legacy(scenario, monkeypatch):
    transport, current, baseline = scenario
    baseline(skip=(1, YOUTUBE_ID))
    current.insert(1, article(2))
    legacy = {"file": f"article-{YOUTUBE_ID}.md", "document": f"{STORE}/documents/legacy", "status": "indexed"}
    job.UPLOAD_MAPPING_PATH.write_text(json.dumps({"store": STORE, "articles": {str(YOUTUBE_ID): legacy}}))
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "")
    monkeypatch.setenv("SYNC_AUTO_ENABLED", "1")
    monkeypatch.setenv("SYNC_SCRAPE_LIMIT", "4")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "1")
    previous = job.SYNC_STATE_PATH.read_bytes()
    assert job.main(["--dry-run"]) == 0
    assert job.SYNC_STATE_PATH.read_bytes() == previous
    assert not transport.calls
    assert job.main([]) == 0
    assert transport.submissions == 1
    current[:] = [article(1, "changed"), article(2), article(YOUTUBE_ID)]
    assert job.main([]) == 0
    assert transport.submissions == 2
    state = load_state(job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH)
    assert state["articles"]["2"]["sha256"]
    assert state["articles"][str(YOUTUBE_ID)]["sha256"] is None
    assert job.main([]) == 0
    assert transport.submissions == 3
    assert job.main([]) == 0
    assert transport.submissions == 3
    logs = "".join(path.read_text(encoding="utf-8") for path in job.LOG_DIR.glob("*.log"))
    assert "deferred=1 baseline_pending=1" in logs
    assert "updated=1" in logs


def test_auto_cap_zero_disables_writes(scenario, monkeypatch):
    transport, _, baseline = scenario
    baseline(skip=(1,))
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "")
    monkeypatch.setenv("SYNC_AUTO_ENABLED", "1")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "0")
    original = job.SYNC_STATE_PATH.read_bytes()
    assert job.main([]) == 0
    assert not transport.calls
    assert job.SYNC_STATE_PATH.read_bytes() == original


@pytest.mark.parametrize("interrupted", [False, True])
def test_legacy_pilot_retains_old_version_and_does_not_resubmit(scenario, tmp_path, monkeypatch, interrupted):
    from pipeline import legacy_pilot
    from pipeline.uploader import UploadError

    transport, _, baseline = scenario
    baseline(skip=(1,))
    monkeypatch.setattr(legacy_pilot, "ARTICLE_ID", "1")
    originals = tmp_path / "originals"
    original = save_article(article(1), originals)
    old_name = f"{STORE}/documents/legacy"
    mapping = {"store": STORE, "articles": {"1": {"file": original.name, "document": old_name, "status": "indexed"}}}
    job.UPLOAD_MAPPING_PATH.write_text(json.dumps(mapping))
    transport.documents[old_name] = {"name": old_name, "state": "STATE_ACTIVE", "displayName": original.name}
    with genai.Client(api_key="mock", http_options=uploader.types.HttpOptions(api_version="v1beta")) as client:
        if interrupted:
            transport.interrupt_poll = True
            with pytest.raises(OSError):
                legacy_pilot.run_pilot(client, STORE, job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH, originals)
            assert "1" not in load_state(job.SYNC_STATE_PATH)["articles"] or not load_state(job.SYNC_STATE_PATH)["articles"]["1"]["sha256"]
            calls = transport.calls.copy()
            journal = job.SYNC_STATE_PATH.read_bytes()
            assert job.main([]) == 1
            assert transport.calls == calls
            assert job.SYNC_STATE_PATH.read_bytes() == journal
            transport.interrupt_poll = False
        result = legacy_pilot.run_pilot(client, STORE, job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH, originals)
        with pytest.raises(UploadError):
            legacy_pilot.run_pilot(client, STORE, job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH, originals)
    assert result["old_document"] == old_name
    assert result["sha256"] == markdown_sha256(original)
    assert result["active_versions_of_pilot"] == 2
    assert transport.submissions == 1
    assert not any(method == "DELETE" for method, _ in transport.calls)
    state = load_state(job.SYNC_STATE_PATH, job.UPLOAD_MAPPING_PATH)
    assert state["articles"]["1"]["retained_document"] == old_name
    assert json.loads(job.UPLOAD_MAPPING_PATH.read_bytes()) == mapping




def test_auto_failure_preserves_completed_articles_and_does_not_resubmit(scenario, monkeypatch):
    transport, current, baseline = scenario
    baseline(skip=(1, YOUTUBE_ID))
    current.insert(1, article(2))
    transport.fail_article = "2"
    monkeypatch.setenv("SYNC_ARTICLE_IDS", "")
    monkeypatch.setenv("SYNC_AUTO_ENABLED", "1")
    monkeypatch.setenv("SYNC_SCRAPE_LIMIT", "4")
    monkeypatch.setenv("SYNC_MAX_MUTATING_ARTICLES", "2")
    assert job.main([]) == 1
    state = load_state(job.SYNC_STATE_PATH)
    assert state["articles"]["1"]["sha256"]
    assert "2" not in state["articles"]
    assert state["pending"]["article_id"] == "2"
    assert job.main([]) == 1
    assert transport.submissions == 2
    after = load_state(job.SYNC_STATE_PATH)
    assert after["articles"] == state["articles"]
    assert after["pending"] == state["pending"]
    assert str(YOUTUBE_ID) in after["deferred_ids"]
