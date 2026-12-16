import hashlib
import json

import pytest

from tracegate.privacy import encode, redact
from tracegate.scenarios import INCIDENTS
from tracegate.tools import (
    Artifacts,
    InvalidPatternError,
    InvalidServiceError,
    InvalidTimeWindowError,
    Tools,
    ToolSchemaError,
    fingerprint,
)


@pytest.mark.parametrize(
    ("updates", "error"),
    [
        ({"service": "checkout-prod"}, InvalidServiceError),
        ({"service": "Checkout API"}, ToolSchemaError),
        ({"service": None}, ToolSchemaError),
        ({"start_ts": "last hour"}, InvalidTimeWindowError),
        ({"start_ts": "2026-11-01T09:30:00"}, InvalidTimeWindowError),
        ({"start_ts": "2026-11-02T09:30:00+00:00"}, InvalidTimeWindowError),
        ({"time_window": "last_1h"}, InvalidTimeWindowError),
        ({"pattern": "PoolTimeout[42]"}, InvalidPatternError),
        ({"arbitrary_extra": True}, ToolSchemaError),
    ],
)
def test_contract_enforced_at_tool_boundary(updates, error):
    tools = Tools(INCIDENTS[0])
    args = tools.parameters(1, "unknown") | updates
    with pytest.raises(error):
        tools.execute("query_error_events", args)


def test_canonical_fingerprint():
    x = {"b": 1, "a": {"f": 3, "g": 4}}
    y = {"a": {"g": 4, "f": 3}, "b": 1}
    assert fingerprint("query", x) == fingerprint("query", y)
    assert fingerprint("query", x) != fingerprint("query", y | {"b": 2})
    assert fingerprint("query", x) != fingerprint("other", x)


def test_content_addressed_lookup_and_bounds():
    store = Artifacts()
    raw = {"series": list(range(300)), "metric": "cpu", "user": "person@example.org"}
    uri = store.store(raw)["artifact_id"]
    assert uri == "artifact://" + hashlib.sha256(encode(redact(raw)).encode()).hexdigest()[:12]
    assert uri == store.store(dict(reversed(raw.items())))["artifact_id"]
    assert "person@example" not in encode(store.data)
    assert len(store.data) == 1
    assert store.read_artifact_slice(uri, "metric")["metric"] == "cpu"
    assert store.read_artifact_slice(uri, "1-2")["1-2"].startswith("{")
    for key in ("0-1", "1-100", "3-1", "missing", "series", "999-1000"):
        with pytest.raises(ToolSchemaError):
            store.read_artifact_slice(uri, key)
    with pytest.raises(ToolSchemaError):
        Artifacts().read_artifact_slice(uri, "metric")


def test_deterministic_recursive_redaction():
    raw = {
        "message": "Call +1 415 555 0198 or dev@example.com from 192.0.2.4. "
        "Bearer secret123.abc api_key=example123 " + "-".join(("sk", "proj", "0123456789")),
        "fields": [
            {
                "access_token": "long plain secret",
                "password": "spaces here",
                "Authorization": "sensitive value",
                "OPENAI_API_KEY": "plain-secret",
            }
        ],
        "total_tokens": 42,
        "input_tokens": 20,
    }
    safe = redact(raw)
    assert safe["total_tokens"] == 42 and safe["input_tokens"] == 20
    assert safe == redact(safe)
    for fragment in (
        "415",
        "dev@",
        "192.0.",
        "secret123",
        "example123",
        "sk-proj",
        "long plain secret",
        "spaces here",
        "sensitive value",
        "plain-secret",
    ):
        assert fragment not in encode(safe)
    assert raw["message"].startswith("Call +1")


def test_gateway_key_and_bearer_redaction():
    sample = "-".join(("sk", "bf", "dummy_1234" * 3))
    assert redact(sample) == "[KEY]"
    assert redact(f"Bearer {sample}") == "[AUTH]"
    assert redact(f"Authorization: Bearer {sample}") == "Authorization: [REDACTED]"


def test_export_has_no_fixture_pii_or_labels_in_prompts(replay):
    artifact = json.dumps(replay)
    assert "@example.invalid" not in artifact and "192.0.2." not in artifact
    assert "[EMAIL]" in artifact and "[IP]" in artifact
    for conversation in replay["conversations"]:
        for turn in conversation["turns"]:
            for span in turn["spans"]:
                if span["op"] == "gen_ai.chat":
                    prompt = span["attributes"]["gen_ai.request.messages"]
                    assert "expected_rca" not in prompt and "rca_correct" not in prompt
