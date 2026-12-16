"""Bounded evidence indexes for v2. Inspect only scrubbed tool responses."""

import math
import re
from collections import Counter

from .llm import tokens
from .privacy import encode
from .tools import Artifacts, ToolSchemaError

# Advisory headers and unbounded narrative fields must not displace structured facts.
FIELDS = (
    "event_signal",
    "metric_signal",
    "release_note",
    "metric",
    "baseline",
    "observed",
    "deployed_minutes_before_alert",
    "onset_minutes_before_alert",
    "diff_scope",
    "scope",
    "intervention",
    "traffic_pct",
    "samples",
    "control_error_pct",
    "canary_error_pct",
    "service",
    "region",
    "revision",
    "action",
    "exception",
    "error_pct",
    "causes",
    "actions",
    "decision",
    "cause",
    "evidence",
    "state",
)
ARRAYS = ("events", "hunks", "series")
COHORT_FIELDS = ("current_error_pct", "previous_error_pct", "scope", "requests_each", "matched")


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def clip(value, limit):
    """Bound arbitrary UTF-8 values without producing invalid JSON."""
    if value is None or number(value) or isinstance(value, bool):
        return value
    raw = value if isinstance(value, str) else encode(value)
    if len(raw.encode()) <= limit:
        return value
    return raw.encode()[:limit].decode(errors="ignore") + "…"


def fits(value, size=850, budget=349):
    text = encode(value)
    return len(text.encode()) <= size and tokens(text) <= budget


def row_fields(row):
    return row if isinstance(row, dict) else {"value": row}


def features(row):
    # Normalize IDs, timestamps and line numbers. A rare key, or a value that
    # breaks an otherwise repeated template, is more useful than a random ID.
    for key, value in row_fields(row).items():
        text = re.sub(r"(?i)\b[0-9a-f]{7,}\b|\d+", "#", encode(value))
        yield key, text


def salient(rows):
    """Find a structural or textual outlier at any depth, without cause keywords."""
    items = [list(features(row)) for row in rows]
    freq = Counter(pair for row in items for pair in row)
    counts = Counter(key for row in items for key, _ in row)
    modes = Counter()
    for (key, _), count in freq.items():
        modes[key] = max(modes[key], count)

    def weight(pair):
        key, _ = pair
        return (len(rows) - counts[key]) + (modes[key] - freq[pair])

    # A changed numeric setting can have the same normalized template. Count
    # exact departures only for fields with a stable majority, never random IDs.
    exact = Counter((k, encode(v)) for row in rows for k, v in row_fields(row).items())
    majority = {k for (k, _), n in exact.items() if n > len(rows) / 2}
    scores = []
    for row, pairs in zip(rows, items, strict=True):
        weights = {}
        for key, text in pairs:
            rank = weight((key, text))
            if key in majority and exact[key, encode(row_fields(row)[key])] == 1:
                rank += 1
            if rank:
                weights[key] = rank
        scores.append(weights)
    idx = max(range(len(rows)), key=lambda i: sum(scores[i].values()))
    return idx, sorted(scores[idx], key=scores[idx].get, reverse=True)


def series_edge(rows):
    """Estimate onset from the largest adjacent change in time order."""
    points = sorted(
        (r["minute"], i, r["value"])
        for i, r in enumerate(rows)
        if isinstance(r, dict) and number(r.get("minute")) and number(r.get("value"))
    )
    if len(points) < 2:
        return None
    jumps = [(b[2] - a[2], b[0], b[1]) for a, b in zip(points, points[1:])]
    delta, minute, idx = max(jumps, key=lambda p: abs(p[0]))
    if delta and abs(delta) > abs(points[0][2]) * 0.05:
        return minute, idx, round(delta, 4)
    return None


def diff_scope(hunks, region):
    scopes = set()
    for hunk in hunks:
        if not isinstance(hunk, dict):
            continue
        scope = hunk.get("region") or hunk.get("scope")
        if isinstance(scope, str):
            scopes.add(scope)
        match = re.search(r"(?:^|/)regions/([^/]+)/", str(hunk.get("path", "")))
        if match:
            scopes.add(match[1])
    if scopes:
        return region in scopes or bool(scopes & {"global", "all", "*"})
    return None


class IndexedArtifacts(Artifacts):
    """An artifact URI identifies a full response. Slice keys use zero-based array offsets."""

    def __init__(self, region):
        super().__init__()
        self.region = region
        self.priority = {}

    def store(self, payload):
        uri, size, safe = self._save(payload)
        toc, previews = {}, {}
        digest = {"artifact_id": uri, "bytes": size, "slice_toc": toc}
        if isinstance(safe.get("cohorts"), dict):
            toc["cohorts"] = {"key": "cohorts"}
        for name in ARRAYS:
            rows = safe.get(name)
            if not isinstance(rows, list) or not rows:
                continue
            entry = {"count": len(rows), "tail": f"{name}[{len(rows) - 1}]"}
            toc[name] = entry
            idx, fields = salient(rows)
            if fields:
                key = f"{name}[{idx}]"
                self.priority[uri, key] = fields
                entry["outlier"] = key
                field = fields[0]
                previews[name] = clip({field: row_fields(rows[idx])[field]}, 84)
            if name == "series" and (edge := series_edge(rows)):
                minute, idx, delta = edge
                entry["edge"] = f"{name}[{idx}]"
                digest.update(onset_minute=minute, value_delta=delta)
            if name == "hunks":
                matches = diff_scope(rows, self.region)
                if matches is not None:
                    digest["diff_matches_region"] = matches
                if "scope" in safe and "diff_scope" not in safe:
                    digest["diff_scope"] = clip(safe["scope"], 64)
        for key in FIELDS:
            if key not in safe:
                continue
            value = safe[key]
            for limit in (168, 64, 24):
                if key in ("causes", "actions"):
                    if not isinstance(value, dict):
                        break
                    candidate = {k: clip(value[k], limit) for k in ("deploy", "dependency") if k in value}
                else:
                    candidate = clip(value, limit)
                if fits({**digest, key: candidate}):
                    digest[key] = candidate
                    break
        if previews and fits({**digest, "anomalies": previews}):
            digest["anomalies"] = previews
        return digest

    def read_artifact_slice(self, artifact_id, key_or_line_range):
        key = key_or_line_range
        data = self.data.get(artifact_id)
        if data is None:
            raise ToolSchemaError("unknown conversation artifact")
        if key == "cohorts" and isinstance(data.get(key), dict):
            row = data[key]
            priority = COHORT_FIELDS
        elif match := re.fullmatch(r"(events|hunks|series)\[(\d{1,8})\]", key):
            name, index = match.groups()
            rows = data.get(name)
            if not isinstance(rows, list) or int(index) >= len(rows):
                raise ToolSchemaError("invalid array offset")
            row = row_fields(rows[int(index)])
            priority = self.priority.get((artifact_id, key), ())
        else:
            return super().read_artifact_slice(artifact_id, key)

        part = {}
        for field in dict.fromkeys([*priority, *row]):
            if field in row:
                value = clip(row[field], 260)
                if fits({**part, field: value}, 640, 180):
                    part[field] = value
        return {"artifact_id": artifact_id, key: part}
