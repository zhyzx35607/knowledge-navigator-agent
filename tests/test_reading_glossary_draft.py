from fastapi import FastAPI
from fastapi.testclient import TestClient

from knowledge_navigator_agent.reading_glossary.glossary import ReadingGlossary, create_router
from navigator.model import ModelClient, ModelConfig


def test_unconfigured_model_returns_service_unavailable_for_draft():
    app = FastAPI()
    app.include_router(create_router(ReadingGlossary(None), ModelClient(ModelConfig())))

    with TestClient(app) as client:
        response = client.post("/api/reading-glossary/draft", json={
            "term": "下凹式绿地", "document_id": "doc-1", "quote": "下凹式绿地",
            "source_version": 1, "source_digest": "digest",
        })

    assert response.status_code == 503
