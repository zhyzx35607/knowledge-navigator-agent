from knowledge_navigator.indexing.core import parse_file


def test_parse_file_splits_utf8_by_characters_and_preserves_crlf_byte_offsets(tmp_path):
    source = "# 研究\r\n🌱甲乙\r\n次行\r\n".encode("utf-8")
    path = tmp_path / "unicode-crlf.md"
    path.write_bytes(source)

    chunks = list(parse_file(path, max_chars=2))

    assert [(heading, text) for _, _, heading, text in chunks] == [
        ("研究", "🌱甲"),
        ("研究", "乙"),
        ("研究", "次行"),
    ]
    assert all(source[start:end].decode("utf-8") == text for start, end, _, text in chunks)
    assert chunks[0][0] == len("# 研究\r\n".encode("utf-8"))
    assert chunks[0][1] == chunks[1][0]
    assert source[chunks[1][1]:chunks[1][1] + 2] == b"\r\n"
    assert chunks[2][0] == chunks[1][1] + 2
