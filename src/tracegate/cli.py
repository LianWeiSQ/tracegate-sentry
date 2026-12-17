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

from .benchmark import ABLATIONS, benchmark
from .llm import Live, Rates, Replay
from .real import RELEASE, diagnose
from .telemetry import attach_sentry_receipts, flush_sentry, init_sentry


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


async def real_run(args, rates, settings):
    async with httpx.AsyncClient(timeout=90) as client:
        return await diagnose(Live(client, settings), rates, args.log_file, args.repo)


def run_diagnosis(args, rates, settings, parser):
    try:
        enabled = init_sentry(release=RELEASE)
        try:
            result = asyncio.run(real_run(args, rates, settings))
        finally:
            receipts = flush_sentry() if enabled else None
    except (OSError, ValueError, RuntimeError, httpx.HTTPError, BadDsn):
        parser.error(
            "Cannot verify diagnosis. Check log, Git checkout, model settings and response schema."
        )
    receipt = (receipts or {}).get(result["trace_id"])
    result["sentry_http_status"] = receipt[1] if receipt and receipt[0] == RELEASE else None
    if args.output:
        save(result, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if enabled and result["sentry_http_status"] != 200:
        parser.error("Sentry HTTP 200 and matching release could not be confirmed.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=["benchmark", "preflight", "diagnose-real"], nargs="?", default="benchmark"
    )
    parser.add_argument(
        "--log-file", type=Path, help="Python traceback to send after scrubbing (diagnose-real)"
    )
    parser.add_argument(
        "--repo", type=Path, help="Include read-only source and Git context from this checkout"
    )
    parser.add_argument("--mode", choices=["live", "replay"])
    parser.add_argument("--limit", type=int, help="incidents per release (live 1-24, recorded replay 1-4)")
    parser.add_argument(
        "--variant",
        choices=["v0", "v1", "v2", "v3", "all", "ablation", "legacy", *ABLATIONS],
        help="default: naive + guarded on Dev-24. Use ablation for four arms, legacy for the binary pair",
    )
    parser.add_argument("--ablation", dest="variant", action="store_const", const="ablation")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--sentry-smoke",
        action="store_true",
        help="require a DSN, run one paired incident and print the trace IDs",
    )
    args = parser.parse_args(argv)
    if args.command == "diagnose-real":
        if not args.log_file or args.mode == "replay":
            parser.error("diagnose-real requires --log-file and uses live mode")
        if args.output and (
            args.output.resolve() == args.log_file.resolve() or args.output.suffix != ".json"
        ):
            parser.error("Choose a distinct .json output file")
    elif args.log_file or args.repo:
        parser.error("--log-file and --repo require diagnose-real")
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
        args.mode = args.mode or ("live" if args.command == "diagnose-real" else "replay")
        if args.sentry_smoke and not settings.get("SENTRY_DSN"):
            parser.error("--sentry-smoke requires SENTRY_DSN")
    limit = 1 if args.sentry_smoke else args.limit
    if args.sentry_smoke:
        stem = "preflight" if preflight else "sentry_smoke"
        filename = f"{stem}_{args.variant}.json" if args.variant else f"{stem}.json"
    elif args.mode == "replay":
        filename = "latest_replay_benchmark.json"
    elif args.variant and args.variant not in ("ablation", "all"):
        filename = f"latest_benchmark_{args.variant}.json"
    else:
        filename = "latest_benchmark.json"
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
    if args.command == "diagnose-real":
        return run_diagnosis(args, rates, settings, parser)
    try:
        enabled = init_sentry(dsn=settings["SENTRY_DSN"]) if preflight else init_sentry()
    except (ValueError, BadDsn):
        parser.error("SENTRY_DSN is invalid")
    try:
        result = asyncio.run(run(args.mode, limit, rates, settings, args.variant))
    except (ValueError, RuntimeError, httpx.HTTPError) as exc:
        if isinstance(exc, httpx.HTTPError):
            parser.error(f"Chat Completions transport failure ({type(exc).__name__})")
        if preflight and isinstance(exc, ValueError):
            parser.error("Invalid model configuration or response. Check the project .env")
        parser.error(str(exc))
    finally:
        receipts = flush_sentry() if enabled else None
    attach_sentry_receipts(result, enabled=enabled, receipts=receipts)
    save(result, output)
    if not preflight:
        print(json.dumps(result["summary"], indent=2))
    print(f"Wrote {args.mode} benchmark to {output}")
    if enabled:
        if receipts is not None:
            delivery = result["sentry_receipts"]
            accepted = delivery["http_200_matching_release"]
            expected = delivery["expected_traces"]
            print(f"Sentry HTTP 200 for {accepted}/{expected} traces with matching releases.")
            if accepted != expected or delivery["dropped_spans"]:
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
