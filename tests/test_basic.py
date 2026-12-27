"""
Offline unit tests for app.py.
No network calls, no WhatsApp tokens, and no ChromaDB downloads required.
Run with: pytest
"""

import hashlib
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Force lightweight keyword mode before importing app so tests never load ChromaDB.
os.environ["RETRIEVER"] = "keyword"

# Allow importing app.py from the project root.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    """Keep tests isolated from each other and from real env vars."""
    app._seen_ids.clear()
    app._rate_hits.clear()
    app._kw_index = None
    monkeypatch.setattr(app, "WA_VERIFY_TOKEN", "test-verify-token")
    monkeypatch.setattr(app, "WA_APP_SECRET", "")
    monkeypatch.setattr(app, "RATE_LIMIT_PER_HOUR", 15)
    monkeypatch.setattr(app, "RETRIEVER", "keyword")


# --------------------------------------------------------------------------
# Emergency detection
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("I have severe chest pain", "en"),
        ("मुझे सीने में दर्द हो रहा है", "hi"),
        ("मला छातीत दुखत आहे", "mr"),
        ("chest mein dard ho raha hai", "hi_rom"),
        ("mala chhatit dukhtay", "mr_rom"),
        ("What is dengue?", None),
    ],
)
def test_emergency_detection(text, expected):
    assert app.check_emergency(text) == expected


def test_emergency_skips_llm(monkeypatch):
    mock_llm = MagicMock()
    monkeypatch.setattr(app, "ask_llm", mock_llm)
    reply = app.build_reply("chest pain ho raha hai")
    assert "112" in reply
    assert "108" in reply
    mock_llm.assert_not_called()


# --------------------------------------------------------------------------
# Dose guard
# --------------------------------------------------------------------------
def test_dose_regex_blocks_500mg():
    assert app.DOSE_PATTERN.search("take 500 mg twice daily") is not None


def test_answer_from_chunks_blocks_leaked_dose(monkeypatch):
    monkeypatch.setattr(app, "ask_llm", lambda system, user, max_tokens=700: "Take 500 mg every 6 hours.\nSOURCES_USED: 1")
    chunks = [{"source": "openFDA", "title": "Paracetamol", "url": "https://example.com", "text": "info"}]
    assert app.answer_from_chunks("fever medicine?", "en", chunks) == app.MSG["en"]["no_dose"]


# --------------------------------------------------------------------------
# Chunking
# --------------------------------------------------------------------------
def test_chunk_text_splits_without_losing_sentences():
    text = " ".join(f"Sentence number {i} explains a basic health topic clearly." for i in range(40))
    chunks = app.chunk_text(text, size=200)
    assert len(chunks) > 1
    assert all(len(c) <= 210 for c in chunks)
    joined = " ".join(chunks)
    assert "Sentence number 0" in joined
    assert "Sentence number 39" in joined


# --------------------------------------------------------------------------
# Webhook, health, and privacy routes
# --------------------------------------------------------------------------
def test_webhook_verify_success_and_wrong_token():
    client = app.app.test_client()

    ok = client.get(
        "/webhook",
        query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-verify-token",
            "hub.challenge": "12345",
        },
    )
    assert ok.status_code == 200
    assert ok.get_data(as_text=True) == "12345"

    bad = client.get(
        "/webhook",
        query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "12345",
        },
    )
    assert bad.status_code == 403


def test_webhook_statuses_only_returns_200_and_sends_nothing(monkeypatch):
    mock_send = MagicMock()
    monkeypatch.setattr(app, "send_whatsapp", mock_send)
    client = app.app.test_client()

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "statuses": [{"id": "wamid.123", "status": "delivered"}]
                        }
                    }
                ]
            }
        ]
    }
    resp = client.post("/webhook", json=payload)
    assert resp.status_code == 200
    mock_send.assert_not_called()


def test_health_and_privacy_routes():
    client = app.app.test_client()

    health = client.get("/health")
    assert health.status_code == 200
    assert health.get_data(as_text=True) == "ok"

    privacy = client.get("/privacy")
    assert privacy.status_code == 200
    html = privacy.get_data(as_text=True)
    assert "contact" in html.lower()
    assert "112" in html
    assert "108" in html


# --------------------------------------------------------------------------
# Greeting detection
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("hi", "en"),
        ("Hello!", "en"),
        ("hey", "en"),
        ("help", "en"),
        ("start", "en"),
        ("namaste", "hi_rom"),
        ("madad", "hi_rom"),
        ("namaskar", "mr_rom"),
        ("नमस्ते", "hi"),
        ("नमस्कार!", "mr"),
        ("मदत", "mr"),
        ("What is dengue?", None),
        ("hi what is dengue?", None),
    ],
)
def test_greeting_detection(text, expected):
    assert app.check_greeting(text) == expected


def test_greeting_skips_llm_and_returns_fixed_message(monkeypatch):
    mock_llm = MagicMock()
    monkeypatch.setattr(app, "ask_llm", mock_llm)
    reply = app.build_reply("namaste")
    assert "MedlinePlus" in reply
    assert "openFDA" in reply
    assert "112" in reply
    assert "108" in reply
    mock_llm.assert_not_called()


# --------------------------------------------------------------------------
# Rate limiter (in-memory, SHA-256 keyed)
# --------------------------------------------------------------------------
def test_rate_limiter_allows_limit_blocks_next_and_hashes_sender():
    raw_number = "919999999999"
    base_time = 1_700_000_000.0

    for i in range(15):
        assert app.is_rate_limited(raw_number, limit=15, now=base_time + i) is False

    # 16th message within the same hour is blocked.
    assert app.is_rate_limited(raw_number, limit=15, now=base_time + 20) is True

    # Raw number must never be stored as a key.
    expected_hash = hashlib.sha256(raw_number.encode("utf-8")).hexdigest()
    assert raw_number not in app._rate_hits
    assert expected_hash in app._rate_hits

    # After 1 hour, messages are allowed again.
    assert app.is_rate_limited(raw_number, limit=15, now=base_time + 3601) is False


def test_handle_message_sends_rate_limit_msg_and_skips_llm(monkeypatch):
    sent = []
    monkeypatch.setattr(app, "send_whatsapp", lambda to, body: sent.append(body))
    mock_llm = MagicMock()
    monkeypatch.setattr(app, "ask_llm", mock_llm)
    monkeypatch.setattr(app, "RATE_LIMIT_PER_HOUR", 1)

    app.handle_message({"id": "m1", "type": "text", "from": "12345", "text": {"body": "hi"}})
    app.handle_message({"id": "m2", "type": "text", "from": "12345", "text": {"body": "hi"}})

    assert len(sent) == 2
    assert sent[0] == app.MSG["en"]["greeting"]
    assert sent[1] == app.RATE_LIMIT_MSG
    mock_llm.assert_not_called()


def test_handle_message_never_rate_limits_emergency(monkeypatch):
    sent = []
    monkeypatch.setattr(app, "send_whatsapp", lambda to, body: sent.append(body))
    monkeypatch.setattr(app, "RATE_LIMIT_PER_HOUR", 1)

    app.handle_message({"id": "m1", "type": "text", "from": "12345", "text": {"body": "hi"}})
    app.handle_message({"id": "m2", "type": "text", "from": "12345", "text": {"body": "chest pain"}})

    assert "112" in sent[1]
    assert "108" in sent[1]


# --------------------------------------------------------------------------
# LLM retry on HTTP 429
# --------------------------------------------------------------------------
def test_ask_llm_retries_once_on_429(monkeypatch):
    monkeypatch.setattr(app, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(app, "LLM_MODEL", "test-model")
    monkeypatch.setattr(app, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(app.time, "sleep", lambda _s: None)

    resp_429 = MagicMock()
    resp_429.status_code = 429

    resp_200 = MagicMock()
    resp_200.status_code = 200
    resp_200.raise_for_status.return_value = None
    resp_200.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": "ok reply"}]}}]
    }

    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return resp_429 if len(calls) == 1 else resp_200

    monkeypatch.setattr(app.requests, "post", fake_post)

    assert app.ask_llm("sys", "user") == "ok reply"
    assert len(calls) == 2


# --------------------------------------------------------------------------
# Auto-index on startup helper (chroma mode) and keyword BM25 mode
# --------------------------------------------------------------------------
def test_ensure_index_ready_warns_when_kb_empty(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(app, "RETRIEVER", "chroma")
    monkeypatch.setattr(app, "KB_DIR", tmp_path)
    assert app.ensure_index_ready() == 0
    assert "empty" in capsys.readouterr().out.lower()


def test_ensure_index_ready_builds_when_collection_empty(monkeypatch, tmp_path):
    (tmp_path / "topic.txt").write_text("SOURCE: Test\nURL: https://example.com\nTITLE: Test\n\nBody text.", encoding="utf-8")
    monkeypatch.setattr(app, "RETRIEVER", "chroma")
    monkeypatch.setattr(app, "KB_DIR", tmp_path)

    fake_col = MagicMock()
    fake_col.count.return_value = 0
    monkeypatch.setattr(app, "get_collection", lambda: fake_col)

    mock_build = MagicMock(return_value=3)
    monkeypatch.setattr(app, "build_index", mock_build)

    assert app.ensure_index_ready() == 3
    mock_build.assert_called_once()


def test_retriever_defaults():
    assert app.resolve_retriever({"RENDER": "true"}) == "keyword"
    assert app.resolve_retriever({}) == "chroma"
    assert app.resolve_retriever({"RENDER": "true", "RETRIEVER": "chroma"}) == "chroma"
    assert app.resolve_retriever({"RETRIEVER": "keyword"}) == "keyword"


def test_keyword_mode_never_imports_chromadb(monkeypatch):
    monkeypatch.setattr(app, "RETRIEVER", "keyword")
    mock_get_col = MagicMock()
    monkeypatch.setattr(app, "get_collection", mock_get_col)

    count = app.ensure_index_ready()
    assert count > 0
    mock_get_col.assert_not_called()
    assert "chromadb" not in sys.modules


def test_keyword_search_dengue_ibuprofen_and_unrelated():
    app.build_keyword_index()

    dengue_hits = app.search_kb("What is dengue?")
    assert dengue_hits
    assert set(dengue_hits[0].keys()) == {"text", "source", "title", "url"}
    assert "dengue" in dengue_hits[0]["title"].lower()

    ibu_hits = app.search_kb("side effects of ibuprofen")
    assert ibu_hits
    assert "ibuprofen" in ibu_hits[0]["title"].lower()

    cake_hits = app.search_kb("how to bake a cake")
    assert cake_hits == []


def test_keyword_search_empty_kb_returns_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "KB_DIR", tmp_path)
    assert app.ensure_index_ready() == 0
    assert app.search_kb("What is dengue?") == []
