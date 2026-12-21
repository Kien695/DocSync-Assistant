import json
from copy import deepcopy
from pathlib import Path

import pytest

from pipeline.state_manager import (
    StateError,
    detect_changes,
    load_state,
    markdown_sha256,
    save_state,
)


STORE = "fileSearchStores/test-store"


def write_article(directory: Path, article_id: str, contents: bytes) -> Path:
    path = directory / f"article-{article_id}.md"
    path.write_bytes(contents)
    return path


def synced_record(article_id: str, path: Path) -> dict:
    return {
        "file": path.name,
        "document": f"{STORE}/documents/doc-{article_id}",
        "sha256": markdown_sha256(path),
        "last_synced_at": "2026-12-20T00:00:00Z",
    }


@pytest.mark.parametrize(
    ("has_baseline", "current_bytes", "expected"),
    [(False, b"initial", "NEW"), (True, b"updated", "UPDATED"), (True, b"initial", "UNCHANGED")],
)
def test_classification_does_not_mark_synced(tmp_path, has_baseline, current_bytes, expected):
    article = write_article(tmp_path, "1", b"initial")
    records = {"1": synced_record("1", article)} if has_baseline else {}
    state = {"store": STORE, "articles": records}
    state_path = tmp_path / "sync-state.json"
    save_state(state_path, state)
    previous_bytes = state_path.read_bytes()
    previous_state = deepcopy(state)

    article.write_bytes(current_bytes)
    assert detect_changes(tmp_path, state)["1"]["status"] == expected
    assert state == previous_state
    assert state_path.read_bytes() == previous_bytes


def test_hash_uses_exact_file_bytes(tmp_path):
    first = write_article(tmp_path, "1", b"abc")
    second = write_article(tmp_path, "2", b"abc")
    assert markdown_sha256(first) == markdown_sha256(second)
    assert markdown_sha256(first) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    first.write_bytes(b"abc\n")
    second.write_bytes(b"abc\r\n")
    assert markdown_sha256(first) != markdown_sha256(second)


def test_missing_state_is_empty_and_stays_missing(tmp_path):
    path = tmp_path / "sync-state.json"
    assert load_state(path) == {"store": None, "articles": {}}
    assert not path.exists()


@pytest.mark.parametrize("contents", ["{truncated", "null", '{"articles": []}', '{"store": null}'])
def test_malformed_or_incomplete_state_is_rejected(tmp_path, contents):
    path = tmp_path / "sync-state.json"
    path.write_text(contents, encoding="utf-8")
    with pytest.raises(StateError):
        load_state(path)
    assert path.read_text(encoding="utf-8") == contents


def test_incomplete_article_record_is_rejected(tmp_path):
    article = write_article(tmp_path, "1", b"existing")
    record = synced_record("1", article)
    del record["last_synced_at"]
    path = tmp_path / "sync-state.json"
    path.write_text(json.dumps({"store": STORE, "articles": {"1": record}}), encoding="utf-8")
    with pytest.raises(StateError, match="timestamp"):
        load_state(path)


def test_state_round_trip_preserves_record_of_missing_article(tmp_path):
    article = write_article(tmp_path, "7", b"existing")
    state = {"store": STORE, "articles": {"7": synced_record("7", article)}}
    path = tmp_path / "state" / "sync-state.json"
    save_state(path, state)
    article.unlink()
    loaded = load_state(path)
    assert loaded == state
    assert detect_changes(tmp_path, loaded) == {}
    assert load_state(path) == state


def test_legacy_mapping_preserves_document_names_without_inventing_hash(tmp_path):
    article = write_article(tmp_path, "31", b"bytes not proven to match the upload")
    upload_mapping = tmp_path / "state.json"
    document = f"{STORE}/documents/doc-31"
    original = {
        "store": STORE,
        "articles": {"31": {"file": article.name, "status": "indexed", "document": document}},
    }
    upload_mapping.write_text(json.dumps(original), encoding="utf-8")
    original_bytes = upload_mapping.read_bytes()
    sync_state = tmp_path / "sync-state.json"
    merged = load_state(sync_state, upload_mapping)
    assert merged["articles"]["31"] == {
        "file": article.name, "document": document, "sha256": None, "last_synced_at": None,
    }
    assert detect_changes(tmp_path, merged)["31"]["status"] == "BASELINE_REQUIRED"
    assert not sync_state.exists()
    assert upload_mapping.read_bytes() == original_bytes

    verified = {"store": STORE, "articles": {"31": synced_record("31", article)}}
    save_state(sync_state, verified)
    assert load_state(sync_state, upload_mapping) == verified
    assert upload_mapping.read_bytes() == original_bytes


def test_failed_atomic_replace_keeps_previous_state(tmp_path, monkeypatch):
    article = write_article(tmp_path, "1", b"original")
    path = tmp_path / "sync-state.json"
    previous = {"store": STORE, "articles": {"1": synced_record("1", article)}}
    save_state(path, previous)

    def fail_replace(self, target):
        raise OSError("simulated interrupted replacement")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated"):
        save_state(path, {"store": STORE, "articles": {}})
    assert load_state(path) == previous
    assert {item.name for item in tmp_path.iterdir()} == {path.name, article.name}
