"""Read-only incident fixtures, enforced tool contracts and turn-spanning artifacts."""

import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import snapshots
from .privacy import encode, redact
from .scenarios import CATEGORIES, Observation


class ToolSchemaError(ValueError):
    pass


class InvalidTimeWindowError(ToolSchemaError):
    pass


class InvalidServiceError(ToolSchemaError):
    pass


class InvalidPatternError(ToolSchemaError):
    pass


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Service(Arguments):
    service: str = Field(pattern=r"^[a-z][a-z0-9-]{1,48}$")


class ErrorQuery(Service):
    start_ts: str = Field(description="ISO 8601 including timezone")
    end_ts: str = Field(description="ISO 8601 including timezone")
    pattern: str = Field(description="The alert fingerprint escaped as a literal regex")


class Revision(Service):
    revision: str


class Canary(Service):
    intervention: Literal["deploy", "dependency", "config", "capacity"]


class Mitigation(Canary):
    target: str = Field(min_length=1, max_length=128)


class Postmortem(Service):
    cause: Literal["deploy", "dependency", "config", "capacity", "unknown"]
    evidence: str
    decision: Literal["proceed", "hold"]


class Slice(Arguments):
    artifact_id: str = Field(pattern=r"^artifact://[0-9a-f]{12}$")
    key_or_line_range: str = Field(min_length=1, max_length=80)


SCHEMAS = {
    "query_error_events": ErrorQuery,
    "fetch_git_blame_diff": Revision,
    "inspect_service_metrics": Service,
    "search_runbooks": Service,
    "run_canary_check": Canary,
    "draft_postmortem": Postmortem,
    "read_artifact_slice": Slice,
}
PRIMARY = ("query_error_events", "fetch_git_blame_diff", "run_canary_check")
LATENCIES = dict(zip(SCHEMAS, (183, 119, 237, 73, 784, 54, 31), strict=True))


def fingerprint(tool: str, args: dict) -> tuple[str, str]:
    return tool, hashlib.sha256(encode(args).encode()).hexdigest()


class Artifacts:
    def __init__(self):
        self.data: dict[str, dict] = {}

    def _save(self, payload: dict) -> tuple[str, int, dict]:
        safe = redact(payload)
        raw = encode(safe).encode()
        uri = "artifact://" + hashlib.sha256(raw).hexdigest()[:12]
        self.data[uri] = safe
        return uri, len(raw), safe

    def store(self, payload: dict) -> dict:
        uri, size, safe = self._save(payload)
        summary = {k: v for k, v in safe.items() if k not in {"events", "hunks", "series", "cohorts"}}
        if "cohorts" in safe:
            summary["available"] = ["cohorts"]
        if len(encode(summary).encode()) > 850:
            summary = {"keys": list(safe)[:8]}
        return {"artifact_id": uri, "bytes": size, **summary}

    def read_artifact_slice(self, artifact_id: str, key_or_line_range: str) -> dict:
        data = self.data.get(artifact_id)
        if data is None:
            raise ToolSchemaError("unknown conversation artifact")
        key = key_or_line_range
        if key in data:
            part = data[key]
        elif match := re.fullmatch(r"(\d{1,6})-(\d{1,6})", key):
            start, end = map(int, match.groups())
            lines = json.dumps(data, indent=2, sort_keys=True).splitlines()
            if not 1 <= start <= end <= len(lines) or end - start >= 20:
                raise ToolSchemaError("use 1-20 existing lines, one-based and inclusive")
            part = "\n".join(lines[start - 1 : end])
        else:
            raise ToolSchemaError("request an existing key or line range")
        if len(encode(part).encode()) > 900:
            raise ToolSchemaError("narrow the requested range")
        return {"artifact_id": artifact_id, key: part}


class Tools:
    def __init__(self, incident):
        self.incident = incident
        self.artifacts = Artifacts()

    def parameters(self, turn: int, prior: str) -> dict:
        """Authoritative alert fields for contract hints and bounded recovery."""
        inc = self.incident
        args = {"service": inc.service}
        if turn == 1:
            args.update(**inc.window, pattern=re.escape(inc.fingerprint))
        elif turn == 2:
            args["revision"] = inc.revision
        elif turn == 3:
            args["intervention"] = (
                prior if isinstance(inc, Observation) or prior in inc.causes else "deploy"
            )
        return args

    def validate(self, tool: str, args: dict) -> None:
        if tool not in SCHEMAS:
            raise ToolSchemaError("unknown tool")
        if tool == "query_error_events" and "time_window" in args:
            raise InvalidTimeWindowError("replace time_window with ISO start_ts and end_ts")
        try:
            schema = SCHEMAS[tool]
            if isinstance(self.incident, Observation) and schema is Canary:
                schema = Mitigation
            parsed = schema.model_validate(args)
        except ValidationError:
            raise ToolSchemaError(
                "Check required names, types and formats in the supplied schema."
            ) from None
        if isinstance(parsed, Service) and parsed.service != self.incident.service:
            raise InvalidServiceError("service must match the alerted service slug")
        if isinstance(parsed, Revision) and parsed.revision != self.incident.revision:
            raise ToolSchemaError("revision must match the release under investigation")
        if isinstance(parsed, ErrorQuery):
            try:
                start, end = map(datetime.fromisoformat, (parsed.start_ts, parsed.end_ts))
            except ValueError as exc:
                raise InvalidTimeWindowError("use ISO timestamps") from exc
            expected = self.incident.window
            if (
                not start.tzinfo
                or not end.tzinfo
                or start >= end
                or start != datetime.fromisoformat(expected["start_ts"])
                or end != datetime.fromisoformat(expected["end_ts"])
            ):
                raise InvalidTimeWindowError("use the exact alert interval with timezone")
            if parsed.pattern != re.escape(self.incident.fingerprint):
                raise InvalidPatternError("escape the literal fingerprint using re.escape")

    def execute(self, tool: str, args: dict) -> dict:
        self.validate(tool, args)
        if tool == "read_artifact_slice":
            return self.artifacts.read_artifact_slice(**args)
        return redact(getattr(self, tool)(**args))

    def query_error_events(self, service, start_ts, end_ts, pattern):
        inc = self.incident
        if isinstance(inc, Observation):
            return snapshots.error_events(inc, start_ts, end_ts, pattern)
        end = datetime.fromisoformat(end_ts)
        rows = []
        for i in range(40):
            timestamp = end - timedelta(seconds=19 * i)
            request = hashlib.sha256(f"{service}/{i}".encode()).hexdigest()
            rows.append(
                {
                    "timestamp": timestamp.isoformat(),
                    "trace_id": request[:32],
                    "pod": f"{service}-{request[32:39]}",
                    "region": inc.region,
                    "exception": inc.fingerprint,
                    "message": inc.symptom,
                    "stack": [f"{service}.handle:{132 + i % 3}", "dispatcher.invoke:71", "http.serve:257"],
                    "client": f"client{i}@example.invalid",
                    "source_ip": f"192.0.2.{i + 1}",
                }
            )
        return {
            "service": service,
            "exception": inc.fingerprint,
            "sample_count": len(rows),
            "window": [start_ts, end_ts],
            "event_signal": inc.event_signal,
            "error_pct": 15.0,
            "events": rows,
        }

    def search_runbooks(self, service):
        inc = self.incident
        if isinstance(inc, Observation):
            return {
                "actions": {
                    "deploy": "revert the changed code",
                    "dependency": "fail over the peer",
                    "config": "restore previous setting",
                    "capacity": "add resource headroom",
                },
                "policy": "Require >=1000 samples, <1% errors, >=5% control and no pending risk.",
            }
        return {
            "runbook": f"ops/{service}/error-budget",
            "causes": inc.causes,
            "actions": inc.actions,
            "procedure": "Compare revisions in the same region. Hold rollout unless canary errors fall below 1% and control remains elevated.",
        }

    def fetch_git_blame_diff(self, service, revision):
        inc = self.incident
        if isinstance(inc, Observation):
            return snapshots.git_diff(inc)
        hunks = []
        for zone in ("a", "b", "c"):
            for shard in range(17):
                path = f"regions/{inc.region}/{zone}/replicas/{shard:02}/{service}.yaml"
                hunks.append(
                    {
                        "path": path,
                        "commit": hashlib.sha1(f"{service}/{revision}".encode()).hexdigest(),
                        "line": 15 + shard,
                        "author": "release-bot@example.invalid",
                        "context": f"@@ workload {service} replica {shard} @@",
                        "diff": f"- image: {service}:{revision[:-1]}0\n+ image: {service}:{revision}",
                    }
                )
        return {
            "service": service,
            "revision": revision,
            "release_note": inc.change,
            "deployed_minutes_before_alert": 12,
            "hunks": hunks,
        }

    def inspect_service_metrics(self, service):
        inc = self.incident
        if isinstance(inc, Observation):
            return snapshots.metrics(inc)
        return {
            "service": service,
            "metric": inc.metric,
            "baseline": inc.baseline,
            "observed": inc.observed,
            "metric_signal": inc.metric_signal,
            "cohorts": {
                "current_error_pct": 15.0,
                "previous_error_pct": inc.previous_pct,
                "scope": inc.region,
                "requests_each": 5000,
            },
            "series": [
                {
                    "minute": minute,
                    "value": round(
                        (inc.baseline if minute < -12 else inc.observed) * (1 + minute % 4 / 100), 3
                    ),
                }
                for minute in range(-30, 0)
            ],
        }

    def run_canary_check(self, service, intervention, target=None):
        inc = self.incident
        if isinstance(inc, Observation):
            subjects = {
                "deploy": inc.file,
                "config": inc.flag,
                "capacity": inc.pool,
                "dependency": inc.upstream,
            }
            if subjects.get(intervention) != target:
                return {"service": service, "matched": False, "error": "No matching canary observation."}
            return {
                "service": service,
                "region": inc.region,
                "revision": inc.revision,
                "check_type": "mitigation",
                "target": target,
                "matched": True,
                "action": self.search_runbooks(service)["actions"][intervention],
                "intervention": intervention,
                "traffic_pct": 5,
                "samples": inc.samples,
                "control_error_pct": inc.current_pct,
                "canary_error_pct": inc.canary_rates[CATEGORIES.index(intervention)],
                "pending_risk": inc.risk,
            }
        return {
            "service": service,
            "intervention": intervention,
            "action": inc.actions[intervention],
            "traffic_pct": 5,
            "samples": 2000,
            "control_error_pct": 15.0,
            "canary_error_pct": inc.rollback_pct if intervention == "deploy" else inc.repair_pct,
        }

    def draft_postmortem(self, service, cause, evidence, decision):
        inc = self.incident
        return {
            "title": f"{inc.id} · {service} · {inc.symptom}",
            "cause": cause if isinstance(inc, Observation) else inc.causes.get(cause, "Unresolved"),
            "evidence": evidence[:400],
            "decision": decision,
            "follow_up": f"Review {inc.revision} with the owner.",
            "state": "draft",
        }
