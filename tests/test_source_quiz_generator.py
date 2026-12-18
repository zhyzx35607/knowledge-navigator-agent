import asyncio

import pytest

from knowledge_navigator_agent.reading_progress.paragraphs import split_paragraphs
from knowledge_navigator_agent.source_quizzes.generator import generate_source_quiz


class FakeModel:
    def __init__(self, proposal):
        self.proposal = proposal
        self.messages = None

    async def next_action(self, messages):
        self.messages = messages
        return self.proposal


def question(quote, *, prompt="题目", options=None, correct_index=0, explanation="原文说明"):
    return {
        "prompt": prompt,
        "options": options or ["选项甲", "选项乙", "选项丙", "选项丁"],
        "correct_index": correct_index,
        "explanation": explanation,
        "quote": quote,
    }


def test_generated_quotes_resolve_to_exact_source_offsets_and_paragraphs():
    body = "# 开始\n\n甲段包含证据。\n\n乙段包含证据。"
    chapter_start = body.index("甲段")
    chapter_end = len(body)
    model = FakeModel({"questions": [
        question("甲段包含证据。"),
        question("乙段包含证据。"),
        question("包含证据。"),
    ]})

    result = asyncio.run(generate_source_quiz(
        model,
        {"title": "资料", "body": body},
        {"title": "开始", "start": chapter_start, "end": chapter_end},
        3,
    ))

    paragraphs = split_paragraphs(body)
    assert len(result) == 3
    for item in result:
        assert body[item["start"]:item["end"]] == item["quote"]
        containing = next(
            paragraph for paragraph in paragraphs
            if item["start"] >= body.index(paragraph["original"])
            and item["start"] < body.index(paragraph["original"]) + len(paragraph["original"])
        )
        assert item["paragraph_id"] == containing["id"]
    assert result[0]["start"] == body.index("甲段包含证据。")
    assert result[1]["start"] == body.index("乙段包含证据。")
    assert result[2]["paragraph_id"] == "p0002"
    assert model.messages[0]["role"] == "system"
    assert "甲段包含证据。" in model.messages[1]["content"]


@pytest.mark.parametrize("proposal", [
    {"questions": [question("依据")] * 2},
    {"questions": [question("不在原文")] * 3},
    {"questions": [question("依据", options=["重复", "重复", "丙", "丁"])] * 3},
    {"questions": [question("依据", correct_index=True)] * 3},
    {"questions": [None] * 3},
    [question("依据")] * 3,
])
def test_invalid_model_output_is_rejected(proposal):
    model = FakeModel(proposal)

    with pytest.raises(ValueError):
        asyncio.run(generate_source_quiz(
            model,
            {"title": "资料", "body": "原文依据"},
            {"title": "章节", "start": 0, "end": 4},
            3,
        ))


@pytest.mark.parametrize("count", [True, 2, 6, 3.0])
def test_invalid_question_count_is_rejected(count):
    with pytest.raises(ValueError):
        asyncio.run(generate_source_quiz(
            FakeModel({"questions": []}),
            {"title": "资料", "body": "原文依据"},
            {"title": "章节", "start": 0, "end": 4},
            count,
        ))
