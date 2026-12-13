"""在正在运行的知径应用中实跑一次阅读小测验流程。

示例：
    KNOWLEDGE_DB=.tmp/reading-quiz.sqlite3 python3 -m uvicorn navigator.main:app --port 8795
    python3 scripts/smoke-reading-quiz.py --url http://127.0.0.1:8795
"""

from __future__ import annotations

import argparse
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "研究方法.md"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8795", help="已启动的应用地址")
    args = parser.parse_args()
    base_url = args.url.rstrip("/")
    body = EXAMPLE.read_text(encoding="utf-8")
    paragraphs = [part for part in body.split("\n\n") if part and not part.startswith("#")]
    selection = "\n\n".join(paragraphs[:2])

    with httpx.Client(base_url=base_url, timeout=15) as client:
        document_response = client.post(
            "/api/documents", json={"title": "合成研究方法（冒烟）", "body": body}
        )
        document_response.raise_for_status()
        document = document_response.json()
        created = client.post(
            "/api/reading-quizzes",
            json={
                "document_id": document["id"],
                "title": "研究方法冒烟测验",
                "selection": selection,
                "question_count": 2,
            },
        )
        created.raise_for_status()
        quiz = created.json()
        first, second = quiz["questions"]
        if any("correct_index" in question for question in quiz["questions"]):
            raise RuntimeError("创建响应不应提前暴露正确答案")
        for question in quiz["questions"]:
            source = question["source"]
            if (
                source["document_id"] != document["id"]
                or body[source["start"]:source["end"]] != source["quote"]
            ):
                raise RuntimeError("题目来源偏移没有逐字指向导入资料原文")
        first_correct_index = first["options"].index(first["source"]["quote"])
        second_correct_index = second["options"].index(second["source"]["quote"])
        second_wrong_index = next(
            index for index in range(len(second["options"])) if index != second_correct_index
        )
        first_answer = client.post(
            f"/api/reading-quizzes/{quiz['id']}/answers",
            json={"question_id": first["id"], "selected_index": first_correct_index},
        )
        first_answer.raise_for_status()
        if first_answer.json()["correct"] is not True:
            raise RuntimeError("正确答案未被识别")
        second_answer = client.post(
            f"/api/reading-quizzes/{quiz['id']}/answers",
            json={"question_id": second["id"], "selected_index": second_wrong_index},
        )
        second_answer.raise_for_status()
        if second_answer.json()["correct"] is not False:
            raise RuntimeError("错题未被识别")
        result = client.post(f"/api/reading-quizzes/{quiz['id']}/submit")
        result.raise_for_status()
        result = result.json()
        review = client.get(f"/api/reading-quizzes/{quiz['id']}/review")
        review.raise_for_status()
        review = review.json()
        citation = review["incorrect"][0]["source"]
        source_url = citation["reader_url"]
        query = parse_qs(urlsplit(source_url).query)
        expected_query = {
            "document_id": [document["id"]],
            "paragraph_id": [citation["paragraph_id"]],
            "start": [str(citation["start"])],
            "end": [str(citation["end"])],
            "version": [str(citation["version"])],
        }
        if any(query.get(key) != value for key, value in expected_query.items()):
            raise RuntimeError("错题出处链接缺少精确的原文段落或版本定位")
        if body[citation["start"]:citation["end"]] != citation["quote"]:
            raise RuntimeError("错题出处偏移与导入资料原文不一致")
        source = client.get(source_url)
        source.raise_for_status()
        if (
            result["score"] != 50
            or review["score_percent"] != 50
            or citation["quote"] not in selection
        ):
            raise RuntimeError("测验得分或错题出处不符合预期")

    print(
        f"冒烟通过：查询选段命中《{document['title']}》v{citation['version']}，"
        f"段落 {citation['paragraph_id']}，字符 [{citation['start']}:{citation['end']}]；"
        f"原文逐字核对通过：“{citation['quote']}”；测验得分 {result['score']} 分，"
        f"来源链接可打开：{source_url}"
    )


if __name__ == "__main__":
    main()

