import json
from types import SimpleNamespace

from pipeline import test_rag
from pipeline.state_manager import save_state


def test_grounding_uses_current_document_and_versioned_filename(tmp_path, monkeypatch):
    store = "fileSearchStores/test-store"
    article_id = test_rag.YOUTUBE_ID
    name = f"article-{article_id}.md"
    old_id = f"{store}/documents/original"
    new_id = f"{store}/documents/replacement"
    digest = "a" * 64
    sync = tmp_path / "sync-state.json"
    legacy = tmp_path / "state.json"
    original = json.dumps({"store": store, "articles": {article_id: {
        "file": name, "document": old_id, "status": "indexed",
    }}})
    legacy.write_text(original, encoding="utf-8")
    save_state(sync, {"store": store, "articles": {article_id: {
        "file": name, "document": new_id, "legacy_document": old_id, "sha256": digest,
        "last_synced_at": "2026-12-21T00:00:00Z",
    }}})
    (tmp_path / name).write_text("# Video\n\nArticle URL: https://example.test/video\n", encoding="utf-8")
    monkeypatch.setattr(test_rag, "ARTICLES_DIR", tmp_path)
    monkeypatch.setattr(test_rag, "SYNC_STATE_PATH", sync)
    monkeypatch.setattr(test_rag, "UPLOAD_MAPPING_PATH", legacy)

    sources = test_rag.load_sources(store)
    assert sources[article_id]["document"] == new_id
    contexts = [
        SimpleNamespace(document_name=document, title=title, uri=None, text=None, file_search_store=store)
        for document, title in [(new_id, None), (None, f"article-{article_id}-{digest}.md"), (old_id, None)]
    ]
    metadata = SimpleNamespace(
        grounding_chunks=[SimpleNamespace(retrieved_context=context) for context in contexts],
        grounding_supports=[],
    )
    response = SimpleNamespace(candidates=[SimpleNamespace(grounding_metadata=metadata)])
    chunks, _ = test_rag.grounding_details(response, sources)
    assert [chunk["article_ids"] for chunk in chunks] == [[article_id], [article_id], []]
    assert legacy.read_text(encoding="utf-8") == original
