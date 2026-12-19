from urllib.parse import urlencode


def citation_source_url(citation):
    document_id = citation.get("document_id")
    citation_id = citation.get("citation_id")
    digest = citation.get("digest") or citation.get("source_digest")
    version = citation.get("version")
    start, end = citation.get("start"), citation.get("end")
    if (not isinstance(document_id, str) or not document_id
            or not isinstance(citation_id, str) or not citation_id
            or not isinstance(digest, str) or not digest
            or isinstance(version, bool) or not isinstance(version, int)
            or isinstance(start, bool) or not isinstance(start, int) or start < 0
            or isinstance(end, bool) or not isinstance(end, int) or end <= start):
        return None
    query = urlencode({
        "document_id": document_id,
        "read": "1",
        "version": version,
        "start": start,
        "end": end,
        "citation_id": citation_id,
        "source_digest": digest,
    })
    return f"/?{query}"
