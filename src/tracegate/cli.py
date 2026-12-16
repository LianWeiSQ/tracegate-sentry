"""Run the paired benchmark or use preflight to check .env with one live pair."""

import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values, load_dotenv
from sentry_sdk.utils import BadDsn, Dsn

from .benchmark import benchmark
from .llm import Live, Rates, Replay
from .telemetry import flush_sentry, init_sentry


def preflight_settings(path: Path) -> dict[str, str]:
    """Use only the project file for this command, even when shell keys exist."""
    if not path.is_file() or path.is_symlink():
        raise ValueError("Create .env from .env.example in the project root")
    fields = {key: (value or "").strip() for key, value in dotenv_values(path, interpolate=False).items()}
    missing = [key for key in ("SENTRY_DSN", "OPENAI_BASE_URL", "TRACEGATE_MODEL") if not fields.get(key)]
    try:
        url = urlsplit(fields.get("OPENAI_BASE_URL", ""))
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        valid_base = (
            url.hostname
            and (url.scheme == "https" or (local and url.scheme == "http"))
            and url.username is None
            and not url.query
            and not url.fragment
            and url.port != 0
            and not url.path.rstrip("/").endswith("/chat/completions")
        )
    except ValueError:
        raise ValueError("Invalid OPENAI_BASE_URL in .env") from None
    if not local and not fields.get("OPENAI_API_KEY"):
        missing.append("OPENAI_API_KEY")
    if missing:
        raise ValueError("Fill these .env fields before preflight: " + ", ".join(missing))
    if not valid_base:
        raise ValueError("Use an HTTPS API base or a local HTTP base without /chat/completions")
    try:
        Dsn(fields["SENTRY_DSN"])
    except (ValueError, BadDsn):
        raise ValueError("Invalid SENTRY_DSN in .env") from None
    return fields


async def run(mode, limit, rates, settings, variant=None):
    if mode == "replay":
        return await benchmark(Replay(), limit, rates, variant=variant)
    async with httpx.AsyncClient(timeout=90) as client:
        return await benchmark(Live(client, settings), limit, rates, variant=variant)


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
    parser.add_argument("command", choices=["benchmark", "preflight"], nargs="?", default="benchmark")
    parser.add_argument("--mode", choices=["live", "replay"])
    parser.add_argument("--limit", type=int, default=24, help="incidents per release (1-24)")
    parser.add_argument(
        "--variant", choices=["v0", "v1", "v2", "v3", "all"], help="default: the v0/v1 pair"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--sentry-smoke",
        action="store_true",
        help="require a DSN, run one paired incident and print the trace IDs",
    )
    args = parser.parse_args(argv)
    env_file = Path.cwd() / ".env"
    preflight = args.command == "preflight"
    if preflight:
        if args.mode == "replay":
            parser.error(
                "preflight requires live mode. Use benchmark --mode replay --sentry-smoke for replay"
            )
        try:
            settings = preflight_settings(env_file)
        except (OSError, UnicodeError):
            parser.error("Unable to read the project .env as UTF-8")
        except ValueError as exc:
            parser.error(str(exc))
        args.mode, args.sentry_smoke = "live", True
    else:
        load_dotenv(env_file, interpolate=False)
        settings = os.environ
        args.mode = args.mode or "replay"
        if args.sentry_smoke and not settings.get("SENTRY_DSN"):
            parser.error("--sentry-smoke requires SENTRY_DSN")
    limit = 1 if args.sentry_smoke else args.limit
    filename = "sentry_smoke.json" if args.sentry_smoke else "latest_benchmark.json"
    filename = "preflight.json" if preflight else filename
    if args.variant:
        filename = f"{Path(filename).stem}_{args.variant}.json"
    output = args.output or Path("artifacts") / filename
    try:
        rates = Rates(
            float(settings.get("TRACEGATE_INPUT_USD_PER_M", "0.15")),
            float(settings.get("TRACEGATE_OUTPUT_USD_PER_M", "0.60")),
        )
    except ValueError:
        parser.error(
            "Set finite nonnegative numbers for TRACEGATE_INPUT_USD_PER_M and TRACEGATE_OUTPUT_USD_PER_M"
        )
    try:
        enabled = init_sentry(dsn=settings["SENTRY_DSN"]) if preflight else init_sentry()
    except (ValueError, BadDsn):
        parser.error("SENTRY_DSN is invalid")
    try:
        result = asyncio.run(run(args.mode, limit, rates, settings, args.variant))
        save(result, output)
    except (ValueError, RuntimeError, httpx.HTTPError) as exc:
        if isinstance(exc, httpx.HTTPError):
            parser.error(f"Chat Completions transport failure ({type(exc).__name__})")
        if preflight and isinstance(exc, ValueError):
            parser.error("Invalid model configuration or response. Check the project .env")
        parser.error(str(exc))
    finally:
        if enabled:
            receipts = flush_sentry()
    if not preflight:
        print(json.dumps(result["summary"], indent=2))
    print(f"Wrote {args.mode} benchmark to {output}")
    if enabled:
        if receipts is not None:
            expected = {
                t["trace_id"]: (row["release"], 200)
                for row in result["conversations"]
                for t in row["turns"]
            }
            accepted = sum(receipts.get(tid) == value for tid, value in expected.items())
            print(f"Sentry HTTP 200 for {accepted}/{len(expected)} traces with matching releases.")
            if accepted != len(expected):
                parser.error("Some traces lack HTTP 200 confirmation. The local report was saved.")
        else:
            print("Flushed Sentry SDK. Verify ingestion in your project.")
        if args.sentry_smoke:
            for row in result["conversations"]:
                print(f"release={row['release']} conversation_id={row['conversation_id']}")
                for turn in row["turns"]:
                    print(f"  turn={turn['turn']} trace_id={turn['trace_id']}")


if __name__ == "__main__":
    main()
