from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from navigator.main import create_app


def test_source_comparison_saves_highlights_reorders_and_restores_source_locations(tmp_path):
    database = tmp_path / "source-comparisons.sqlite3"
    sources = [
        ("湿地监测记录", "观测结论：湿地水位保持稳定。风险：连续降雨。"),
        ("档案扫描流程", "观测结论：扫描完整率达到百分之九十八。风险：旧纸张易碎。"),
        ("树荫步行调查", "观测结论：遮荫路段增加了步行意愿。风险：样本集中在夏季。"),
    ]
    saved = {}

    with TestClient(create_app(database)) as client:
        documents = []
        for title, body in sources:
            response = client.post("/api/documents", json={"title": title, "body": body})
            assert response.status_code == 201, response.text
            documents.append(response.json())

        notebook_response = client.post("/api/highlight-notebooks", json={"name": "对照摘录"})
        assert notebook_response.status_code == 201, notebook_response.text
        notebook_id = notebook_response.json()["id"]
        excerpts = {}
        for source, (title, body) in zip(documents, sources):
            quote = "观测结论：" + body.split("观测结论：", 1)[1].split("。", 1)[0] + "。"
            start = body.index(quote)
            response = client.post(f"/api/highlight-notebooks/{notebook_id}/excerpts", json={
                "document_id": source["id"], "version": source["version"],
                "start": start, "end": start + len(quote), "quote": quote,
            })
            assert response.status_code == 201, response.text
            excerpts[source["id"]] = response.json()["excerpt"]

        response = client.post("/api/source-comparisons", json={
            "title": "三份资料观点对照",
            "document_ids": [item["id"] for item in documents],
            "dimensions": ["结论", "数据", "风险"],
        })
        assert response.status_code == 201, response.text
        comparison_id = response.json()["id"]
        comparison = response.json()
        by_name = {dimension["name"]: dimension for dimension in comparison["dimensions"]}

        added = client.post(f"/api/source-comparisons/{comparison_id}/dimensions", json={"name": "依据"})
        assert added.status_code == 201, added.text
        basis_id = added.json()["dimensions"][-1]["id"]
        renamed = client.patch(
            f"/api/source-comparisons/{comparison_id}/dimensions/{basis_id}",
            json={"name": "研究方法"},
        )
        assert renamed.status_code == 200, renamed.text
        ordered_ids = [by_name["数据"]["id"], by_name["结论"]["id"], basis_id, by_name["风险"]["id"]]
        reordered = client.put(f"/api/source-comparisons/{comparison_id}/dimensions/order",
                               json={"dimension_ids": ordered_ids})
        assert reordered.status_code == 200, reordered.text

        for source in documents:
            available = client.get("/api/source-comparisons/highlights",
                                   params={"document_id": source["id"]}).json()
            excerpt = next(item for item in available if item["id"] == excerpts[source["id"]]["id"])
            cell = client.patch(
                f"/api/source-comparisons/{comparison_id}/cells/{by_name['结论']['id']}/{source['id']}",
                json={"excerpt": {"notebook_id": notebook_id, "excerpt_id": excerpt["id"]}},
            )
            assert cell.status_code == 200, cell.text
            saved[source["id"]] = cell.json()["excerpt"]

        text_cell = client.patch(
            f"/api/source-comparisons/{comparison_id}/cells/{by_name['数据']['id']}/{documents[0]['id']}",
            json={"text": "记录中没有给出可横向比较的统一数值。"},
        )
        assert text_cell.status_code == 200, text_cell.text
        assert client.get(f"/api/source-comparisons/{comparison_id}").status_code == 200

    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/source-comparisons/{comparison_id}").json()
        assert [item["name"] for item in restored["dimensions"]] == ["数据", "结论", "研究方法", "风险"]
        assert restored["dimensions"][0]["cells"][documents[0]["id"]]["text"] == "记录中没有给出可横向比较的统一数值。"
        for source in documents:
            excerpt = restored["dimensions"][1]["cells"][source["id"]]["excerpt"]
            assert excerpt == saved[source["id"]]
            location = parse_qs(urlsplit(excerpt["source_url"]).query)
            assert location["document_id"] == [source["id"]]
            assert location["version"] == [str(source["version"])]
            assert int(location["start"][0]) < int(location["end"][0])
            assert client.get(excerpt["source_url"]).status_code == 200
