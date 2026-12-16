"""Run the paired benchmark or a one-incident Sentry smoke test."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path

import httpx
import sentry_sdk
from dotenv import load_dotenv
from sentry_sdk.utils import BadDsn

from .benchmark import benchmark
from .llm import Live, Rates, Replay
from .telemetry import init_sentry


async def run(mode, limit, rates):
    if mode == "replay":
        return await benchmark(Replay(), limit, rates)
    async with httpx.AsyncClient(timeout=90) as client:
        return await benchmark(Live(client), limit, rates)


def save(data, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=output.parent, delete=False, encoding="utf8") as handle:
        temp = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            handle.write("\n")
            handle.close()
            temp.replace(output)
        finally:
            temp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["benchmark"], nargs="?", default="benchmark")
    parser.add_argument("--mode", choices=["live", "replay"], default="replay")
    parser.add_argument("--limit", type=int, default=24, help="paired incidents (1-24)")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--sentry-smoke",
        action="store_true",
        help="require a DSN, run one paired incident and print the trace IDs",
    )
    args = parser.parse_args(argv)
    load_dotenv(Path.cwd() / ".env", interpolate=False)
    if args.sentry_smoke and not os.getenv("SENTRY_DSN"):
        parser.error("--sentry-smoke requires SENTRY_DSN")
    limit = 1 if args.sentry_smoke else args.limit
    output = args.output or Path("artifacts") / (
        "sentry_smoke.json" if args.sentry_smoke else "latest_benchmark.json"
    )
    try:
        enabled = init_sentry()
    except BadDsn:
        parser.error("SENTRY_DSN is invalid")
    try:
        rates = Rates(
            float(os.getenv("TRACEGATE_INPUT_USD_PER_M", "0.15")),
            float(os.getenv("TRACEGATE_OUTPUT_USD_PER_M", "0.60")),
        )
        result = asyncio.run(run(args.mode, limit, rates))
        save(result, output)
    except (ValueError, RuntimeError, httpx.HTTPError) as exc:
        if isinstance(exc, httpx.HTTPError):
            parser.error(f"Chat Completions transport failure ({type(exc).__name__})")
        parser.error(str(exc))
    finally:
        if enabled:
            sentry_sdk.flush(timeout=30)
    print(json.dumps(result["summary"], indent=2))
    print(f"Wrote {args.mode} benchmark to {output}")
    if enabled:
        print("Flushed Sentry SDK. Verify ingestion in your project.")
        if args.sentry_smoke:
            for row in result["conversations"]:
                print(row["conversation_id"], *(t["trace_id"] for t in row["turns"]))


if __name__ == "__main__":
    main()
