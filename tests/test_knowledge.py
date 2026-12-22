"""Unit tests for core.knowledge."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE_DIR = ROOT / "core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

import knowledge
import storage


def test_chunk_text_overlap_and_empty():
    assert knowledge.chunk_text("") == []
    assert knowledge.chunk_text("   \n\t ") == []
    text = "a" * 120
    chunks = knowledge.chunk_text(text, max_chars=50, overlap=10)
    assert len(chunks) == 3
    assert len(chunks[0]) == 50
    assert len(chunks[1]) == 50
    assert len(chunks[2]) == 40


def test_import_dedupe_list_search_delete(tmp_path: Path):
    db_path = tmp_path / "kb.db"
    md_file = tmp_path / "faq.md"
    md_file.write_text(
        "退货政策：支持 7 天无理由退货。\nShipping policy: Free international shipping over USD 200.",
        encoding="utf-8",
    )

    with storage.connect(db_path) as conn:
        first = knowledge.import_document(conn, md_file, title="售后 FAQ")
        assert first["status"] == "imported"
        assert first["chunk_count"] == 1

        dup = knowledge.import_document(conn, md_file, title="售后 FAQ 副本")
        assert dup["status"] == "duplicate"
        assert dup["doc_id"] == first["doc_id"]

        docs = knowledge.list_documents(conn)
        assert len(docs) == 1
        assert docs[0]["title"] == "售后 FAQ"

        zh_hits = knowledge.search_chunks(conn, "退货政策", limit=5)
        assert zh_hits
        hit = zh_hits[0]
        assert hit["doc_id"] == first["doc_id"]
        assert hit["title"] == "售后 FAQ"
        assert hit["chunk_index"] == 0
        assert "chunk_id" in hit and "text" in hit and hit["score"] > 0

        en_hits = knowledge.search_chunks(conn, "international shipping", limit=5)
        assert en_hits and en_hits[0]["doc_id"] == first["doc_id"]

        deleted = knowledge.delete_document(conn, first["doc_id"])
        assert deleted == {"doc_id": first["doc_id"], "deleted": True}
        assert knowledge.list_documents(conn) == []


def test_import_raw_text(tmp_path: Path):
    db_path = tmp_path / "kb_text.db"
    with storage.connect(db_path) as conn:
        res = knowledge.import_document(conn, "报价有效期为 15 个工作日。", title="报价说明", doc_type="text")
        assert res["status"] == "imported"
        hits = knowledge.search_chunks(conn, "报价有效期")
        assert len(hits) == 1
        assert hits[0]["title"] == "报价说明"


def test_playbooks_cover_five_scenes():
    playbooks = knowledge.list_playbooks()
    ids = {p["id"] for p in playbooks}
    assert ids == {
        "hr_recruiting",
        "foreign_trade",
        "ecommerce_support",
        "procurement_finance",
        "dev_ops",
    }
    for pb in playbooks:
        assert pb["automation_level"] == "draft_only"
        assert pb["extract_fields"]
        assert pb["export_columns"]
        assert pb["reply_tone"]
    assert knowledge.get_playbook("foreign_trade")["name"] == "外贸 B2B"
    assert knowledge.get_playbook("nonexistent") is None


def test_evaluate_faq_whitelist_defaults_off_and_guards_risk():
    meta = {
        "risk_level": "low",
        "category": "faq",
        "sender_address": "buyer@example.com",
        "subject": "Order shipping status",
    }
    assert knowledge.evaluate_faq_whitelist(meta, None)["allowed"] is False
    assert knowledge.evaluate_faq_whitelist(meta, {})["allowed"] is False
    assert knowledge.evaluate_faq_whitelist(meta, {"enabled": False, "allowed_categories": ["faq"]})["allowed"] is False

    rules = {"enabled": True, "allowed_categories": ["faq"]}
    high_risk = dict(meta, risk_level="high")
    assert knowledge.evaluate_faq_whitelist(high_risk, rules)["allowed"] is False
    assert knowledge.evaluate_faq_whitelist(meta, rules)["allowed"] is True
    assert knowledge.evaluate_faq_whitelist(dict(meta, category="billing"), rules)["allowed"] is False
