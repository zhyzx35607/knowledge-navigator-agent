import csv
import io
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from navigator.flashcards import Flashcards
from navigator.reading_trails import ReadingTrails
from navigator.store import Store


def app_services(path):
    store = Store(path)
    store.initialize()
    trails = ReadingTrails(store)
    trails.initialize()
    cards = Flashcards(store)
    cards.initialize()
    return store, trails, cards


def test_due_review_schedule_and_progress_survive_restart(tmp_path):
    database = tmp_path / "cards.db"
    _, _, cards = app_services(database)
    item = cards.create({
        "prompt": "What is the weekly review for?",
        "answer": "To decide what to continue, change, or stop.",
        "passage": "A weekly review helps you decide what to continue, change, or stop.",
        "document_id": "weekly-review",
    })
    assert item in cards.due()

    reviewed_at = datetime.now(UTC)
    reviewed = cards.review(item["id"], "good", reviewed_at)
    assert reviewed["last_confidence"] == "good"
    assert reviewed["repetitions"] == 1
    assert reviewed["interval_days"] == 1
    assert cards.due(now=reviewed_at) == []

    _, _, restarted = app_services(database)
    restored = restarted.get(item["id"])
    assert restored["due_at"] == reviewed["due_at"]
    assert restored["last_reviewed_at"] == reviewed["last_reviewed_at"]
    assert restored["last_confidence"] == "good"

    again = restarted.review(item["id"], "again", reviewed_at + timedelta(days=1))
    assert again["repetitions"] == 0
    assert again["interval_days"] == 0
    assert datetime.fromisoformat(again["due_at"]) == reviewed_at + timedelta(days=1, minutes=10)


def test_sets_filter_unmastered_cards_and_persist_review_state(tmp_path):
    database = tmp_path / "cards.db"
    _, _, cards = app_services(database)
    set_item = cards.create_set("重点概念")
    prompts = ["第一题", "第二题", "第三题"]
    saved = cards.create_many([{
        "prompt": prompt, "answer": f"答案：{prompt}", "passage": f"原文：{prompt}",
        "document_id": "learning-notes", "set_id": set_item["id"],
    } for prompt in prompts])

    assert {card["prompt"] for card in cards.list(set_item["id"])} == set(prompts)
    assert len(cards.unmastered(set_item["id"])) == 3
    reviewed = cards.review(saved[0]["id"], "good")
    assert reviewed["mastered"] is True
    assert {card["id"] for card in cards.unmastered(set_item["id"])} == {
        saved[1]["id"], saved[2]["id"]}
    assert next(item["card_count"] for item in cards.sets()
                if item["id"] == set_item["id"]) == 3

    _, _, restarted = app_services(database)
    assert restarted.get(saved[0]["id"])["mastered"] is True
    assert restarted.get(saved[0]["id"])["set_title"] == "重点概念"
    assert {card["id"] for card in restarted.unmastered(set_item["id"])} == {
        saved[1]["id"], saved[2]["id"]}


def test_excerpt_tags_source_location_and_review_stats_survive_restart(tmp_path):
    database = tmp_path / "cards.db"
    _, _, cards = app_services(database)
    card = cards.create({
        "prompt": "摘录说明了什么？", "answer": "定期回顾帮助调整行动。",
        "passage": "定期回顾帮助调整行动。", "document_id": "weekly-review",
        "source_title": "每周回顾指南", "paragraph_id": "p0002", "start": 48, "end": 60,
        "tags": ["复盘", "方法", "复盘"],
    })
    assert card["source_title"] == "每周回顾指南"
    assert card["tags"] == ["复盘", "方法"]
    assert card["source_position"] == {"paragraph_id": "p0002", "start": 48, "end": 60}
    assert "paragraph_id=p0002" in card["source_url"]
    assert "start=48" in card["source_url"] and "end=60" in card["source_url"]

    reviewed_at = datetime.fromisoformat(card["created_at"])
    reviewed = cards.review(card["id"], "known", reviewed_at)
    assert reviewed["last_confidence"] == "good"
    stats = cards.stats(reviewed_at)
    assert stats["total_count"] == 1
    assert stats["due_count"] == 0
    assert stats["reviewed_today"] == 1
    assert stats["due_by_date"] == {reviewed["due_at"][:10]: 1}

    _, _, restarted = app_services(database)
    assert restarted.get(card["id"])["source_url"] == card["source_url"]
    assert restarted.get(card["id"])["tags"] == ["复盘", "方法"]


def test_card_edit_and_exports_keep_source_and_trail_item_links(tmp_path):
    _, trails, cards = app_services(tmp_path / "cards.db")
    trail = trails.create("Review route", [SimpleNamespace(
        id=None, document_id="learning-notes", question="What makes a card useful?", notes="",
    )])
    step = trail["steps"][0]
    card = cards.create({
        "prompt": step["question"], "answer": "A focused prompt with a source.",
        "passage": "A useful knowledge card records one small fact and its source.",
        "document_id": step["document_id"], "trail_id": trail["id"],
        "trail_step_id": step["id"],
    })
    assert card["card_id"] == card["id"]
    assert card["source_title"]
    assert card["source_url"] == "/?read=1&document_id=learning-notes"
    assert card["trail_item_url"] == f"/?trail_id={trail['id']}&step_id={step['id']}"

    edited = cards.update(card["id"], {"answer": "One fact, with its evidence."})
    assert edited["answer"] == "One fact, with its evidence."
    assert edited["trail_step_id"] == step["id"]

    markdown = cards.export_markdown()
    assert "One fact, with its evidence." in markdown
    assert card["source_url"] in markdown
    assert card["trail_item_url"] in markdown
    rows = list(csv.DictReader(io.StringIO(cards.export_csv())))
    assert rows[0]["source_url"] == card["source_url"]
    assert rows[0]["trail_url"] == card["trail_item_url"]
    assert rows[0]["passage"] == card["passage"]


def test_card_rejects_trail_item_from_a_different_source(tmp_path):
    _, trails, cards = app_services(tmp_path / "cards.db")
    trail = trails.create("Review route", [SimpleNamespace(
        id=None, document_id="weekly-review", question="What is a weekly review?", notes="",
    )])
    with pytest.raises(ValueError, match="必须关联来源资料"):
        cards.create({
            "prompt": "Question", "answer": "Answer", "passage": "Evidence",
            "document_id": "learning-notes", "trail_id": trail["id"],
            "trail_step_id": trail["steps"][0]["id"],
        })


def test_batch_card_creation_rolls_back_if_a_later_source_is_invalid(tmp_path):
    _, _, cards = app_services(tmp_path / "cards.db")
    batch = [
        {"prompt": "Valid", "answer": "Answer", "passage": "Evidence",
         "document_id": "learning-notes"},
        {"prompt": "Invalid", "answer": "Answer", "passage": "Evidence",
         "document_id": "missing-source"},
    ]

    with pytest.raises(LookupError, match="来源资料不存在"):
        cards.create_many(batch)

    assert cards.list() == []
