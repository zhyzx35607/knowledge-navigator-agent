import pytest

from navigator.note_links import find_heading, normalize_source_path, parse_note_links


def document(document_id, source_path, collection_id=None):
    return {"id": document_id, "title": f"标题 {document_id}",
            "source_path": source_path, "collection_id": collection_id}


def test_relative_unicode_paths_and_percent_encoding_keep_exact_offsets():
    body = "😀 开场。\n\n参看[中文笔记](../参考/%E4%B8%AD%E6%96%87%20%E7%AC%94%E8%AE%B0.md#%E6%A0%87%E9%A2%98)和[同级](./同级.md)。"
    documents = [document("chinese", "知识库/参考/中文 笔记.md"),
                 document("sibling", "知识库/专题/同级.md")]
    links = parse_note_links("知识库/专题/起点.md", body, documents)
    assert [link["target_document_id"] for link in links] == ["chinese", "sibling"]
    assert links[0]["fragment"] == "标题"
    assert links[0]["start"] == body.index("[中文笔记]")
    assert body[links[0]["start"]:links[0]["end"]].startswith("[中文笔记](../参考/")
    assert links[0]["paragraph_id"] == "p0002"
    for link in links:
        assert link["status"] == "resolved" and link["resolved"] is True
        assert body[link["context_start"]:link["context_end"]] == link["context"]
        assert link["context"] == body.split("\n\n")[1]


def test_full_collapsed_shortcut_and_multiline_reference_definitions():
    body = ("[完整][  ReF label ]、[折叠][]、[快捷]、[多行][next]和[未定义]。\n\n"
            '[ref LABEL]: ../目标.md#标题 "说明"\n'
            "[折叠]: ../目标.md\n[快捷]: <../目标.md>\n[next]:\n ../目标.md\n"
            "[unused]: missing.md")
    links = parse_note_links("notes/source.md", body, [document("target", "目标.md")])
    assert [link["text"] for link in links] == ["完整", "折叠", "快捷", "多行"]
    assert {link["target_document_id"] for link in links} == {"target"}
    assert links[0]["fragment"] == "标题"
    assert body[links[0]["start"]:links[0]["end"]] == "[完整][  ReF label ]"


def test_external_links_images_and_code_are_excluded():
    body = ("[可见](target.md) [网络](https://example.test/note.md) "
            "[协议相对](//example.test/note.md) [邮件](mailto:reader@example.test) "
            "[文件](file:///tmp/note.md) [其他协议](obsidian://open)\n\n"
            "![图像](target.md) ![引用图片][target] ` [行内](target.md) ` "
            "`` ` [长定界](target.md) ` ``\n\n"
            "```markdown\n[围栏](target.md)\n```\n\n"
            "~~~\n[另一围栏](target.md)\n~~~\n\n"
            "    [缩进](target.md)\n\t[制表符](target.md)\n\n"
            "<!-- [注释](target.md) -->\n[target]: target.md")
    links = parse_note_links("source.md", body, [document("target", "target.md")])
    assert [link["text"] for link in links] == ["可见"]


@pytest.mark.parametrize("href", [
    "../../outside.md", "%2e%2e/%2e%2e/outside.md", "/absolute.md", "%2Fabsolute.md",
    "//host/note.md", "C:/note.md", "javascript:alert(1)", "%00bad.md", "%7Fbad.md",
    "..%5C..%5Coutside.md", "%5Cabsolute.md", "attachment.png", "readme.txt",
])
def test_unsafe_targets_are_ignored(href):
    assert parse_note_links("notes/source.md", f"[无效]({href})", []) == []


def test_missing_links_remain_visible_and_anchor_only_links_resolve_to_self():
    body = "[断链](missing.md#丢失) [本页](#标题) [空路径]()"
    links = parse_note_links("notes/source.md", body,
                             [document("source", "notes/source.md")])
    assert links[0]["status"] == "missing" and links[0]["resolved"] is False
    assert links[0]["target_document_id"] is None and links[0]["target_title"] is None
    assert links[0]["target_source_path"] == "notes/missing.md"
    assert links[0]["fragment"] == "丢失"
    assert [link["target_document_id"] for link in links[1:]] == ["source", "source"]
    assert links[1]["fragment"] == "标题" and links[2]["fragment"] == ""


def test_duplicate_paths_are_ambiguous_and_collections_are_isolated():
    documents = [document("first", "notes/target.md", "collection-a"),
                 document("second", "notes/target.md", "collection-b"),
                 document("ungrouped", "notes/target.md")]
    body = "[目标](target.md)"
    ambiguous = parse_note_links("notes/source.md", body, documents)[0]
    assert ambiguous["status"] == "ambiguous"
    assert ambiguous["target_document_id"] is None and ambiguous["resolved"] is False
    assert {candidate["id"] for candidate in ambiguous["target_candidates"]} == {"first", "second", "ungrouped"}
    scoped = parse_note_links("notes/source.md", body, documents, collection_id="collection-a")[0]
    assert scoped["target_document_id"] == "first"
    ungrouped = parse_note_links("notes/source.md", body, documents, collection_id=None)[0]
    assert ungrouped["target_document_id"] == "ungrouped"
    documents.append(document("duplicate", "notes/target.md", "collection-a"))
    duplicate = parse_note_links("notes/source.md", body, documents, collection_id="collection-a")[0]
    assert duplicate["status"] == "ambiguous" and duplicate["target_document_id"] is None
    missing = parse_note_links("notes/source.md", body, documents, collection_id="absent")[0]
    assert missing["status"] == "missing"


def test_labels_titles_and_balanced_or_escaped_destinations():
    body = ('[括号](a(b).md "链接标题") [转义](a\\(b\\).md) '
            '[空格](<a b.md> "说明") [A &amp; B\\!](target.md?view=read#part)')
    documents = [document("parentheses", "notes/a(b).md"),
                 document("spaces", "notes/a b.md"), document("target", "notes/target.md")]
    links = parse_note_links("notes/source.md", body, documents)
    assert [link["target_document_id"] for link in links] == ["parentheses", "parentheses", "spaces", "target"]
    assert links[-1]["text"] == "A & B!" and links[-1]["fragment"] == "part"
    assert links[2]["href"] == "a b.md"


def test_repeated_crlf_paragraphs_have_distinct_context_offsets():
    paragraph = "😀 [重复](target.md)"
    body = f"前言\r\n\r\n{paragraph}\r\n\r\n{paragraph}"
    links = parse_note_links("source.md", body, [document("target", "target.md")])
    assert [link["paragraph_id"] for link in links] == ["p0002", "p0003"]
    assert [link["context_start"] for link in links] == [body.index(paragraph), body.rindex(paragraph)]
    assert [link["start"] for link in links] == [body.index("[重复]"), body.rindex("[重复]")]
    assert all(link["context"] == paragraph for link in links)


@pytest.mark.parametrize("source_path", [None, "", "/source.md", "../source.md", "C:/source.md"])
def test_missing_or_unsafe_source_paths_do_not_guess_a_base_directory(source_path):
    assert parse_note_links(source_path, "[目标](target.md)", [document("target", "target.md")]) == []


def test_path_normalization_is_posix_relative_and_unicode_preserving():
    assert normalize_source_path("笔记/专题/../目标.md") == "笔记/目标.md"
    assert normalize_source_path("./笔记/目标.md") == "笔记/目标.md"
    assert normalize_source_path("笔记\\目标.md") == "笔记/目标.md"
    assert normalize_source_path("笔记/../../目标.md") is None


def test_heading_lookup_returns_unicode_offsets_and_stable_paragraph_ids():
    body = "😀 开场\r\n\r\n## 中文 标题！\r\n正文\r\n\r\n## 中文 标题！\r\n\r\nEnglish **Heading**\r\n---"
    first = find_heading(body, "%E4%B8%AD%E6%96%87-%E6%A0%87%E9%A2%98")
    assert first["title"] == "中文 标题！" and first["fragment"] == "中文-标题"
    assert first["start"] == body.index("## 中文")
    assert body[first["start"]:first["end"]] == "## 中文 标题！"
    assert first["paragraph_id"] == "p0002"
    assert body[first["context_start"]:first["context_end"]] == first["context"]
    repeated = find_heading(body, "中文-标题-1")
    assert repeated["start"] == body.rindex("## 中文") and repeated["paragraph_id"] == "p0003"
    english = find_heading(body, "english-heading")
    assert english["title"] == "English Heading" and english["paragraph_id"] == "p0004"
    assert body[english["start"]:english["end"]] == "English **Heading**\r\n---"
    assert find_heading(body, "中文 标题！")["start"] == first["start"]
    assert find_heading(body, "不存在") is None


def test_heading_lookup_ignores_code_comments_and_handles_closing_markers():
    body = "```\n# 隐藏\n```\n\n    # 缩进\n\n<!--\n# 注释\n-->\n\n### `真实` 标题 ###"
    assert find_heading(body, "隐藏") is None
    assert find_heading(body, "缩进") is None
    assert find_heading(body, "注释") is None
    heading = find_heading(body, "真实-标题")
    assert heading["title"] == "真实 标题"
    assert body[heading["start"]:heading["end"]] == "### `真实` 标题 ###"


def test_escaped_link_markers_and_unclosed_code_span_remain_plain_text():
    body = r"\[不是链接](missing.md) \![是链接](target.md) `未关闭 [有效](target.md)"
    links = parse_note_links("source.md", body, [document("target", "target.md")])
    assert [link["text"] for link in links] == ["是链接", "有效"]


def test_empty_body_has_no_links_or_headings():
    assert parse_note_links("source.md", "", []) == []
    assert find_heading("", "missing") is None
