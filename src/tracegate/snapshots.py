"""Real local reads over authored data. No sleeps, network access or changes to a checkout."""

import json
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from .privacy import encode


def _read(path):
    with path.open(encoding="utf8") as stream:
        return [json.loads(line) for line in stream]


def error_events(inc, start_ts, end_ts, pattern):
    start, end = map(datetime.fromisoformat, (start_ts, end_ts))
    # Materialize an export with out-of-window and nonmatching events as well.
    with TemporaryDirectory() as folder:
        log = Path(folder) / "errors.jsonl"
        with log.open("w", encoding="utf8") as stream:
            for n in range(240):
                row = {
                    "timestamp": (end - timedelta(seconds=n * min(20, inc.onset_age_min / 3))).isoformat(),
                    "exception": inc.fingerprint if n % 4 == 0 else "ClientDisconnected",
                    "region": inc.region,
                    "service": inc.service,
                    "request": f"req-{n}",
                    "stack": [f"{inc.file}:4 in handle", "rpc/client.py:74 in dispatch"],
                    "detail": inc.exception if n % 4 == 0 else "client hung up",
                    "peer": inc.upstream,
                    "resource": inc.pool,
                    "setting": inc.flag,
                }
                stream.write(encode(row) + "\n")
        events = [
            row
            for row in _read(log)
            if start <= datetime.fromisoformat(row["timestamp"]) < end
            and datetime.fromisoformat(row["timestamp"]) >= end - timedelta(minutes=inc.onset_age_min)
            and re.fullmatch(pattern, row["exception"])
        ]
    if not events:
        raise ValueError("No matching error evidence in the requested interval")
    return {"sample": events[0], "sample_count": len(events), "events": events}


def git_diff(inc):
    # Do not load host git configuration, hooks or credentials. All paths are
    # controlled scratch files. git diff --no-index needs no commits or index.
    with TemporaryDirectory() as folder:
        env = {
            "PATH": os.defpath,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }

        def git(*args, codes=(0,)):
            p = subprocess.run(
                ["git", *args], cwd=folder, env=env, text=True, capture_output=True, timeout=5, check=False
            )
            if p.returncode not in codes:
                raise RuntimeError("Local git snapshot unavailable")
            return p.stdout

        git("init", "--quiet", "--template=")
        for name, statement in (("base", inc.before), ("candidate", inc.after)):
            Path(folder, name).write_text(
                "def handle(request):\n    span = start_timer()\n    try:\n"
                f"        {statement}\n    finally:\n        span.end()\n",
                encoding="utf8",
            )
        patch = git("diff", "--no-ext-diff", "--no-textconv", "--no-index", "base", "candidate", codes=(1,))
        hunks = [line for line in patch.splitlines() if line.startswith(("@@", "+ ", "- "))]
        if not hunks:
            raise ValueError("No changed lines in revision")
        end = datetime.fromisoformat(inc.window["end_ts"])
        region = inc.deploy_region or inc.region
        return {
            "file": inc.file,
            "revision": inc.revision,
            "hunks": hunks,
            "scope": {
                "service": inc.service,
                "region": region,
                "alert_region": inc.region,
                "changed_identifiers": sorted(set(re.findall(r"[A-Za-z_]\w*", " ".join(hunks[1:])))),
            },
            "deployed_at": (end - timedelta(minutes=inc.deploy_age_min)).isoformat(),
            "reloaded_at": (end - timedelta(minutes=inc.reload_age_min)).isoformat(),
            "runtime_reload": {inc.flag: inc.flag_change},
        }


def metrics(inc):
    with TemporaryDirectory() as folder:
        path = Path(folder) / "metrics.jsonl"
        with path.open("w", encoding="utf8") as stream:
            for minute in range(-60, 0):
                for revision, rate in (("previous", inc.previous_pct), ("current", inc.current_pct)):
                    stream.write(
                        encode(
                            {
                                "minute": minute,
                                "revision": revision,
                                "region": inc.region,
                                "errors": round(10 * (rate if minute >= -inc.onset_age_min else 0.2)),
                                "requests": 1000,
                            }
                        )
                        + "\n"
                    )
        series = _read(path)
    cohorts = {}
    for revision in ("previous", "current"):
        recent = [r for r in series if r["revision"] == revision and r["minute"] >= -inc.onset_age_min]
        cohorts[revision + "_error_pct"] = round(
            100 * sum(r["errors"] for r in recent) / sum(r["requests"] for r in recent), 3
        )
    start = min(row["minute"] for row in series if row["errors"] > 2)
    end = datetime.fromisoformat(inc.window["end_ts"])
    return {
        "summary": {
            "cohorts": cohorts,
            "onset_at": (end + timedelta(minutes=start)).isoformat(),
            "onset_after_deploy_min": inc.deploy_age_min + start,
            "onset_after_reload_min": inc.reload_age_min + start,
            "region": inc.region,
            "observation": inc.metric,
            "peer": inc.upstream,
            "resource": inc.pool,
        },
        "series": series,
    }
