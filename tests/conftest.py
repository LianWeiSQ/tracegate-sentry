import asyncio

import pytest
import sentry_sdk

from tracegate.benchmark import benchmark
from tracegate.llm import Replay


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for key in (
        "SENTRY_DSN",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "TRACEGATE_MODEL",
        "TRACEGATE_PROVIDER",
        "TRACEGATE_INPUT_USD_PER_M",
        "TRACEGATE_OUTPUT_USD_PER_M",
    ):
        monkeypatch.delenv(key, raising=False)
    before = sentry_sdk.get_global_scope().client
    yield
    if sentry_sdk.get_global_scope().client is not before:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(before)


@pytest.fixture(scope="session")
def replay():
    return asyncio.run(benchmark(Replay(), variant="legacy"))
