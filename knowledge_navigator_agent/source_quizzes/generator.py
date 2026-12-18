"""Generate evidence-grounded multiple-choice questions for a source chapter."""
from __future__ import annotations

import json
from collections.abc import Mapping

from knowledge_navigator_agent.reading_progress.paragraphs import split_paragraphs


def _chapter_context(source: Mapping, chapter: Mapping) -> tuple[str, int, int, str]:
    body = source.get("body")
    start = chapter.get("start")
    end = chapter.get("end")
    if not isinstance(body, str):
        raise ValueError("来源正文无效")
    if type(start) is not int or type(end) is not int:
        raise ValueError("章节位置无效")
    if start < 0 or end <= start or end > len(body):
        raise ValueError("章节位置超出来源正文范围")
    return body, start, end, body[start:end]


def _paragraph_id_at(body: str, position: int) -> str:
    search_from = 0
    for paragraph in split_paragraphs(body):
        text = paragraph["original"]
        paragraph_start = body.find(text, search_from)
        if paragraph_start < 0:
            break
        paragraph_end = paragraph_start + len(text)
        if paragraph_start <= position < paragraph_end:
            return paragraph["id"]
        search_from = paragraph_end
    raise ValueError("题目引用无法对应到来源段落")


async def generate_source_quiz(model, source, chapter, question_count: int) -> list[dict]:
    """Ask the configured model for questions and validate every source anchor."""
    if not isinstance(source, Mapping) or not isinstance(chapter, Mapping):
        raise ValueError("来源或章节信息无效")
    if type(question_count) is not int or not 3 <= question_count <= 5:
        raise ValueError("题目数量必须在 3 到 5 之间")

    body, chapter_start, _, chapter_text = _chapter_context(source, chapter)
    request = {
        "来源标题": source.get("title", ""),
        "章节标题": chapter.get("title", ""),
        "题目数量": question_count,
        "章节原文": chapter_text,
    }
    proposal = await model.next_action([
        {
            "role": "system",
            "content": (
                "你是严谨的资料阅读测验编写助手。只能依据用户给出的章节原文出题，"
                "不得依赖外部知识，也不得补造原文没有支持的事实。生成指定数量的单项选择题；"
                "每题必须有一个明确正确答案和恰好四个不同的选项。quote 必须是章节原文中"
                "连续、逐字一致的非空片段，explanation 必须说明原文依据。仅返回 JSON 对象，"
                "格式为 {\"questions\":[{\"prompt\":\"...\",\"options\":[\"...\",\"...\",\"...\",\"...\"],"
                "\"correct_index\":0,\"explanation\":\"...\",\"quote\":\"...\"}]}。"
                "correct_index 从 0 开始。所有题目文字使用简体中文。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps(request, ensure_ascii=False),
        },
    ])

    if not isinstance(proposal, Mapping):
        raise ValueError("模型未返回有效的小测验对象")
    questions = proposal.get("questions")
    if not isinstance(questions, list) or len(questions) != question_count:
        raise ValueError("模型返回的题目数量无效")

    validated = []
    for question in questions:
        if not isinstance(question, Mapping):
            raise ValueError("模型返回的题目格式无效")

        prompt = question.get("prompt")
        options = question.get("options")
        correct_index = question.get("correct_index")
        explanation = question.get("explanation")
        quote = question.get("quote")

        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("题目内容不能为空")
        if (not isinstance(options, list) or len(options) != 4
                or any(not isinstance(option, str) or not option.strip() for option in options)):
            raise ValueError("每道题必须包含四个非空文本选项")
        if len({option.strip() for option in options}) != 4:
            raise ValueError("每道题的四个选项必须互不相同")
        if type(correct_index) is not int or not 0 <= correct_index < len(options):
            raise ValueError("正确答案下标无效")
        if not isinstance(explanation, str) or not explanation.strip():
            raise ValueError("答案解释不能为空")
        if not isinstance(quote, str) or not quote.strip() or quote not in chapter_text:
            raise ValueError("题目引用必须逐字出现在章节原文中")

        start = chapter_start + chapter_text.find(quote)
        end = start + len(quote)
        validated.append({
            "prompt": prompt.strip(),
            "options": [option.strip() for option in options],
            "correct_index": correct_index,
            "explanation": explanation.strip(),
            "quote": quote,
            "paragraph_id": _paragraph_id_at(body, start),
            "start": start,
            "end": end,
        })

    return validated
