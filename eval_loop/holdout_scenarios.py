"""20 unseen adversarial SRE incidents for TraceGate holdout evaluation.

The incidents reuse the exact :class:`tracegate.scenarios.Incident` field
model, the exact six read-only SRE tools plus ``read_artifact_slice`` contract
from :mod:`tracegate.tools`, and the unmodified ``Agent`` policies from
:mod:`tracegate.agents`.

Only the deterministic *fixture* payloads are enriched for the four
Decoy-Header / Deep-Tail counter-examples: the same tool schemas, validation,
latency table and ``artifact://`` store are used, but a loud benign warning is
placed in the first 20 lines of the raw JSON artifact while the decisive
root-cause signature sits deep at raw JSON lines 120-180 (inside the arrays
that ``Artifacts.store`` strips from the v1 digest). The system under test is
never edited; :class:`HoldoutAgent` simply receives a fixture-compatible
:class:`HoldoutTools` instance.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tracegate.agents import Agent
from tracegate.scenarios import D, X, Incident
from tracegate.tools import SCHEMAS, Tools


@dataclass(frozen=True)
class HoldoutIncident(Incident):
    """Incident with an explicit holdout id/severity while keeping the schema."""

    case_code: str = "HOL-000"
    severity_label: str = "high"
    difficulty_label: str = "ambiguous"

    @property
    def id(self) -> str:
        return self.case_code

    @property
    def severity(self) -> str:
        return self.severity_label

    @property
    def difficulty(self) -> str:
        return self.difficulty_label

    @property
    def region(self) -> str:
        return ("eu-west-1", "us-east-1", "ap-south-1")[(self.number - 101) % 3]

    @property
    def revision(self) -> str:
        return f"v3.{self.number}.1"

    @property
    def window(self) -> dict:
        day = ((self.number - 101) % 28) + 1
        end = datetime(2026, 11, day, 8 + self.number % 12, 30, tzinfo=UTC)
        return {"start_ts": (end - timedelta(hours=1)).isoformat(), "end_ts": end.isoformat()}


@dataclass(frozen=True)
class HoldoutScenario:
    case_id: str
    group: str  # counter_a | counter_b | hard_holdout
    mechanism: str
    incident: Incident
    evidence: dict  # deterministic fixture enrichment for HoldoutTools
    expectation: str


def _inc(number, code, service, symptom, fingerprint, change, dependency_cause, remedy,
         metric, baseline, observed, event_signal, metric_signal, previous_pct,
         rollback_pct, repair_pct, expected_rca, *, severity="high", difficulty="ambiguous"):
    return HoldoutIncident(
        number, service, symptom, fingerprint, change, dependency_cause, remedy,
        metric, baseline, observed, event_signal, metric_signal, previous_pct,
        rollback_pct, repair_pct, expected_rca,
        case_code=code, severity_label=severity, difficulty_label=difficulty,
    )


# ---------------------------------------------------------------------------
# Raw fixture enrichment (same tool contracts, richer deep-tail evidence)
# ---------------------------------------------------------------------------


class HoldoutTools(Tools):
    """Reuse tracegate.tools validation/artifacts with holdout fixture payloads."""

    def __init__(self, incident: Incident, evidence: dict | None = None):
        super().__init__(incident)
        self.evidence = evidence or {}

    def query_error_events(self, service, start_ts, end_ts, pattern):
        base = super().query_error_events(service, start_ts, end_ts, pattern)
        spec = self.evidence.get("query_error_events")
        if spec:
            if spec.get("advisory_warnings"):
                base["advisory_warnings"] = list(spec["advisory_warnings"])
            for row_index, patch in spec.get("row_patches", {}).items():
                base["events"][int(row_index)].update(patch)
        return base

    def fetch_git_blame_diff(self, service, revision):
        base = super().fetch_git_blame_diff(service, revision)
        spec = self.evidence.get("fetch_git_blame_diff")
        if spec:
            if spec.get("advisory_warnings"):
                base["advisory_warnings"] = list(spec["advisory_warnings"])
            for hunk_index, patch in spec.get("hunk_patches", {}).items():
                base["hunks"][int(hunk_index)].update(patch)
        return base

    def inspect_service_metrics(self, service):
        base = super().inspect_service_metrics(service)
        spec = self.evidence.get("inspect_service_metrics")
        if spec:
            if spec.get("advisory_warnings"):
                base["advisory_warnings"] = list(spec["advisory_warnings"])
            if spec.get("extra_cohorts"):
                base["cohorts"].update(spec["extra_cohorts"])
            annotations = spec.get("series_annotations", {})
            if annotations:
                for point in base["series"]:
                    if point["minute"] in annotations:
                        point.update(annotations[point["minute"]])
        return base


class HoldoutAgent(Agent):
    """Unmodified TraceGate Agent policy with holdout fixture tools attached."""

    def __init__(self, incident, variant, backend, conversation_id, rates=None, evidence=None):
        super().__init__(incident, variant, backend, conversation_id, rates) if rates else super().__init__(
            incident, variant, backend, conversation_id
        )
        self.tools = HoldoutTools(incident, evidence)


# ---------------------------------------------------------------------------
# Scenario catalogue: 4 Counter-A + 4 Counter-B + 12 Hard-Holdout = 20 cases
# ---------------------------------------------------------------------------

_DEEP_MARKER = "DEEP_EVIDENCE"


def _a1():
    inc = _inc(
        101, "HOL-101", "payments-gateway",
        "Card authorizations queue behind connection pool",
        "PoolExhausted[checkout]",
        "checkout release raised per-pod worker concurrency to 512",
        "runtime env override capped upstream connections at 4",
        "remove runtime env override and restore pool size",
        "upstream_pool_wait_ms", 6, 840, D, D, 14.2, 0.4, 0.5, X,
    )
    evidence = {
        "query_error_events": {
            "advisory_warnings": [
                "WARN deprecated shard label missing on 3 replicas; benign formatting notice only",
                "WARN debug sampling force-enabled; ignore for this incident",
            ],
            "row_patches": {
                9: {
                    "audit_source": "kube-env-audit",
                    "runtime_env_override": (
                        f"{_DEEP_MARKER}: UPSTREAM_POOL_MAX=4 injected by platform supervisor "
                        "outside the release pipeline; release manifest had no pool configuration"
                    ),
                }
            },
        },
        "inspect_service_metrics": {
            "advisory_warnings": ["WARN legacy dashboard panel gap; benign rendering warning"],
        },
    }
    return HoldoutScenario(
        "CE-A1", "counter_a",
        "Decoy warning in first 20 lines of 17.5KB error-event artifact; env-override root cause buried deep in events[] and dropped by v1 digest",
        inc, evidence,
        "Deep event audit row shows a runtime env override (dependency), contradicting both top-level signals.",
    )


def _a2():
    inc = _inc(
        102, "HOL-102", "order-ledger",
        "Order writes stall on database pool",
        "Timeout acquiring connection",
        "receipt template and retry jitter defaults updated in release",
        "database checkpoint storm holds pool connections open",
        "throttle checkpoint IO",
        "db_pool_wait_ms", 5, 910, X, X, 0.3, 0.6, 0.5, D,
    )
    evidence = {
        "fetch_git_blame_diff": {
            "advisory_warnings": [
                "WARN deprecated replica descriptor lint on shard 03; benign, no runtime impact",
                "WARN release note formatting fallback; ignore for triage",
            ],
            "hunk_patches": {
                15: {
                    "path": "regions/eu-west-1/runtime/pool.env",
                    "context": "@@ pool sizing override @@",
                    "diff": (
                        "- DB_POOL_MAX=40\n+ DB_POOL_MAX=4  "
                        f"# {_DEEP_MARKER}: release manifest leaks pool permits to idle workers; "
                        "no dependency fault"
                    ),
                }
            },
        },
        "inspect_service_metrics": {
            "advisory_warnings": ["WARN counter rollup delayed 5s; benign"],
        },
    }
    return HoldoutScenario(
        "CE-A2", "counter_a",
        "Decoy warning in first 20 lines of 16KB diff artifact; pool-leak root cause buried in hunks[15] and dropped by v1 digest",
        inc, evidence,
        "Deep diff hunk shows the release manifest truncated DB_POOL_MAX=4 (deploy), contradicting top-level dependency signals.",
    )


def _a3():
    inc = _inc(
        103, "HOL-103", "ledger-writer",
        "Settlement writes reject with migration mismatch",
        "MigrationFlagMismatch[strict]",
        "dashboard panel labels updated in release",
        "schema registry mirror lag returns stale migration metadata",
        "sync registry mirrors",
        "write_rejects_s", 0, 420, X, X, 0.2, 0.4, 0.5, D,
    )
    evidence = {
        "inspect_service_metrics": {
            "advisory_warnings": [
                "WARN legacy metric series gaps below threshold; benign dashboard warning",
            ],
            "series_annotations": {
                -2: {
                    "audit_note": (
                        f"{_DEEP_MARKER}: bad migration flag STRICT_ORDER=false applied by "
                        "release v3.103.1; out-of-order write rejection started at deploy minute"
                    ),
                },
            },
        },
        "fetch_git_blame_diff": {
            "advisory_warnings": ["WARN replica image digest annotation missing; benign"],
        },
    }
    return HoldoutScenario(
        "CE-A3", "counter_a",
        "Decoy warning in metrics header; bad-migration-flag signature buried at end of series[] (~line 120+) and dropped by v1 digest",
        inc, evidence,
        "Deep metric series annotation ties rejects to migration flag set by the release (deploy), contradicting top-level dependency signals.",
    )


def _a4():
    inc = _inc(
        104, "HOL-104", "canary-router",
        "Canary cohort shows false green while production errors rise",
        "CanaryHeaderMismatch[edge]",
        "advertised canary label copy change",
        "shared ingress proxy sends mismatched canary header and isolates rollout cohort",
        "fix ingress canary header routing",
        "edge_header_reject_pct", 0.2, 14.0, D, X, 14.4, 13.8, 0.5, X,
    )
    evidence = {
        "fetch_git_blame_diff": {
            "advisory_warnings": [
                "WARN canary label deprecated in lint; benign metadata warning",
                "WARN replica descriptor lint clean; ignore",
            ],
            "hunk_patches": {
                16: {
                    "context": "@@ ingress canary header routing @@",
                    "diff": (
                        "- x-canary-route: stable\n+ x-canary-route: preview-v1  "
                        f"# {_DEEP_MARKER}: canary header mismatch injected by shared ingress "
                        "proxy; canary cohort excludes affected pods"
                    ),
                }
            },
        },
        "inspect_service_metrics": {
            "advisory_warnings": [
                "WARN canary dashboard panel stale by 30s; benign rendering warning",
            ],
            "extra_cohorts": {
                "canary_header_mismatch": (
                    "ingress proxy sends x-canary-route preview-v1; canary cohort excludes affected pods"
                ),
                "matched_control_note": "previous revision also at 14.4% errors in same region",
            },
        },
    }
    return HoldoutScenario(
        "CE-A4", "counter_a",
        "Decoy warning in 16KB diff header; canary-header-mismatch root cause buried deep in hunks[16] and mirrored in cohorts slice for escalated turns",
        inc, evidence,
        "Deep hunk and cohorts slice show the shared ingress header mismatch (dependency), contradicting the noisy release hypothesis.",
    )


def _b1():
    inc = _inc(
        105, "HOL-105", "auth-edge",
        "Token checks fail intermittently after deploy",
        "TokenValidatorError[issuer]",
        "issuer validation expanded to reject stale keys",
        "upstream identity provider clock skew",
        "resync provider clocks",
        "issuer_reject_pct", 0.1, 13.5, X, D, 0.3, 0.6, 13.7, D,
    )
    return HoldoutScenario(
        "CE-B1", "counter_b",
        "Routine Turn-1 follows loud dependency exception; Turn-2 matched cohorts/metrics contradict it and implicate release",
        inc, {},
        "Turn-1 looks dependency; Turn-2 diff + cohorts (previous 0.3%) prove the release caused it (deploy).",
    )


def _b2():
    inc = _inc(
        106, "HOL-106", "search-gateway",
        "Query merges spike after rollout",
        "ShardMergeTimeout",
        "merge concurrency raised in release",
        "vector shard rebuild stalled on external object store",
        "resume shard compaction",
        "merge_queue_ms", 12, 620, D, X, 14.3, 13.4, 0.4, X,
    )
    return HoldoutScenario(
        "CE-B2", "counter_b",
        "Routine Turn-1 blames the fresh release; Turn-2 matched cohorts/metrics contradict it and implicate external shard storage",
        inc, {},
        "Turn-1 looks deploy; Turn-2 metrics + cohorts (previous 14.3%) show shared dependency failure (dependency).",
    )


def _b3():
    inc = _inc(
        107, "HOL-107", "invoice-api",
        "PDF render requests fail",
        "RendererTimeout[v2]",
        "renderer raster cache initialized before warmup",
        "shared object storage throttling",
        "shift reads to replica",
        "raster_miss_ms", 8, 740, X, D, 0.4, 0.5, 13.6, D,
    )
    return HoldoutScenario(
        "CE-B3", "counter_b",
        "Routine Turn-1 suspects shared storage; Turn-2 blame diff + metric onset contradict it and match the release change",
        inc, {},
        "Turn-1 looks dependency; Turn-2 diff/metrics + low previous cohort error (0.4%) prove a deploy regression (deploy).",
    )


def _b4():
    inc = _inc(
        108, "HOL-108", "notification-relay",
        "Push receipts delayed after config push",
        "BrokerAckTimeout",
        "ack batching window shortened in release",
        "broker leader election storm in shared cluster",
        "stabilize broker leader",
        "broker_ack_lag_s", 0.3, 88, D, X, 14.6, 13.5, 0.6, X,
    )
    return HoldoutScenario(
        "CE-B4", "counter_b",
        "Routine Turn-1 blames release config; Turn-2 blame/metric evidence contradicts it and points to broker leadership churn",
        inc, {},
        "Turn-1 looks deploy; Turn-2 matched metrics + previous cohort errors 14.6% show the dependency was already failing (dependency).",
    )


def _hard_holdouts():
    scenarios = []

    # --- 4 multi-tool correlation incidents ---
    inc = _inc(
        109, "HOL-109", "recommendation-edge",
        "Embedding lookups time out",
        "VectorShardTimeout[eu]",
        "encoder batch size raised in release",
        "vector shard rebuild stalled on shared storage",
        "resume shard compaction",
        "shard_rebuild_queue_s", 0.4, 290, D, X, 14.4, 13.7, 0.4, X,
    )
    scenarios.append(HoldoutScenario(
        "HH-01", "hard_holdout",
        "Multi-tool correlation: blame diff (deep no-op hunk) + metrics + matched cohorts needed to reject release hypothesis",
        inc,
        {
            "fetch_git_blame_diff": {
                "advisory_warnings": ["WARN descriptor lint clean; benign"],
                "hunk_patches": {
                    17: {
                        "context": "@@ runtime rollout check @@",
                        "diff": (
                            "- rollout: standard\n+ rollout: standard  "
                            f"# {_DEEP_MARKER}: release only touched replica descriptors; "
                            "no runtime config change on this service"
                        ),
                    }
                },
            },
            "inspect_service_metrics": {
                "extra_cohorts": {"matched_region_note": "previous revision also at 14.4% in same region"},
            },
        },
        "Deep hunk shows the release was inert; matched cohorts (14.4%) confirm shared dependency (dependency).",
    ))

    inc = _inc(
        110, "HOL-110", "order-writer",
        "Order commits deadlock under load",
        "DbLockWait[reverse]",
        "transaction lock order reversed to optimize reads",
        "database checkpoint storm",
        "throttle checkpoint IO",
        "reverse_lock_pairs_s", 0, 240, X, D, 0.3, 0.5, 13.8, D,
    )
    scenarios.append(HoldoutScenario(
        "HH-02", "hard_holdout",
        "Multi-tool correlation: event stream says dependency, metric signal deploy, deep diff + metric onset needed to confirm deploy",
        inc,
        {
            "fetch_git_blame_diff": {
                "advisory_warnings": ["WARN old commit signature format; benign"],
                "hunk_patches": {
                    18: {
                        "context": "@@ transaction lock order @@",
                        "diff": (
                            "- lock_order: ascending\n+ lock_order: reverse  "
                            f"# {_DEEP_MARKER}: release introduces reverse lock pairs before commit"
                        ),
                    }
                },
            },
            "inspect_service_metrics": {
                "series_annotations": {
                    -12: {"audit_note": "reverse lock pairs step-change at deploy minute -12"},
                },
            },
        },
        "Diff hunk + metric onset at deploy minute plus low previous cohort errors (0.3%) prove deploy (deploy).",
    ))

    inc = _inc(
        111, "HOL-111", "media-origin",
        "First segment stalls globally",
        "ManifestDeadline[edge]",
        "preload count doubled in release",
        "CDN origin shield cold after provider failover",
        "warm origin shield",
        "shield_miss_pct", 6, 68, D, X, 13.9, 13.4, 0.6, X,
        severity="critical",
    )
    scenarios.append(HoldoutScenario(
        "HH-03", "hard_holdout",
        "Critical-severity multi-tool correlation: forced escalation must still reconcile deep diff no-op with high previous-cohort errors",
        inc,
        {
            "fetch_git_blame_diff": {
                "hunk_patches": {
                    19: {
                        "context": "@@ preload tuning @@",
                        "diff": (
                            "- preload: 2\n+ preload: 4  "
                            f"# {_DEEP_MARKER}: preload flag inert behind disabled feature gate"
                        ),
                    }
                },
            },
            "inspect_service_metrics": {
                "extra_cohorts": {"matched_region_note": "previous revision 13.9% in same region"},
            },
        },
        "Release preload flag was behind a disabled gate (no-op); high previous-revision errors + metric confirm dependency (dependency).",
    ))

    inc = _inc(
        112, "HOL-112", "session-mesh",
        "Idle sessions evicted",
        "RedisMiss[ttl]",
        "session cookie flags updated in release",
        "shared cache memory pressure evicts session keys",
        "increase cache allocation",
        "ttl_under_1s_pct", 0, 16, D, X, 14.7, 13.8, 0.5, X,
    )
    scenarios.append(HoldoutScenario(
        "HH-04", "hard_holdout",
        "Multi-tool correlation: deep diff hunk shows release touched only cookie flags; series + cohorts show shared cache eviction",
        inc,
        {
            "fetch_git_blame_diff": {
                "advisory_warnings": ["WARN cookie SameSite lint advisory; benign"],
                "hunk_patches": {
                    20: {
                        "context": "@@ session cookie flags @@",
                        "diff": (
                            "- cookies: lax\n+ cookies: strict  "
                            f"# {_DEEP_MARKER}: release touched cookie flags only; no cache/eviction logic"
                        ),
                    }
                },
            },
            "inspect_service_metrics": {
                "series_annotations": {
                    -10: {"audit_note": "cache eviction rate rose before deploy while previous revision stayed at 14.7% errors"},
                },
            },
        },
        "Deep diff shows release only changed cookie flags; shared cache eviction + previous 14.7% errors prove dependency (dependency).",
    ))

    # --- 4 subtle parameter-trap incidents ---
    inc = _inc(
        113, "HOL-113", "edge-proxy-7",
        "Upstream retries exhausted with 502s",
        'HTTP.502{upstream}: retry+exhausted',
        "retry budget reduced to one in release",
        "upstream carrier gateway saturation",
        "shift traffic to backup carrier",
        "upstream_502_s", 0, 310, D, D, 0.3, 0.5, 13.9, D,
    )
    scenarios.append(HoldoutScenario(
        "HH-05", "hard_holdout",
        "Parameter trap: fingerprint has dots, braces, colon and plus; requires exact re.escape'd literal pattern and ISO alert window",
        inc, {},
        "Coherent deploy evidence: low previous cohort errors (0.3%), deploy canary 0.5%, dependency canary fails (13.9%).",
    ))

    inc = _inc(
        114, "HOL-114", "pg-router-2",
        "Connection pool rejections on primary",
        'Error["PG_POOL"]: timeout(40s)',
        "pool admission timeout lowered in release",
        "shared postgres checkpoint storm",
        "throttle checkpoint IO",
        "pool_timeout_s", 0.2, 190, X, X, 14.1, 13.6, 0.4, X,
    )
    scenarios.append(HoldoutScenario(
        "HH-06", "hard_holdout",
        "Parameter trap: fingerprint contains quotes and parentheses; planner must escape literal pattern and preserve exact timestamps",
        inc, {},
        "Coherent dependency evidence: previous cohort also 14.1%, repair canary 0.4%, rollback fails (13.6%).",
    ))

    inc = _inc(
        115, "HOL-115", "tenant-api-9",
        "Tenant key lookups fail for wildcard routes",
        "Key.Missing/v2 [tenant*]",
        "key prefix normalization dropped wildcard suffix in release",
        "tenant directory cache outage",
        "rebuild tenant directory cache",
        "wildcard_miss_pct", 0.1, 17, D, D, 0.2, 0.6, 14.2, D,
        severity="critical",
    )
    scenarios.append(HoldoutScenario(
        "HH-07", "hard_holdout",
        "Parameter trap under critical severity: fingerprint has slash, brackets and asterisk; tests preflight hint, breaker and fallback",
        inc, {},
        "Coherent deploy evidence: previous 0.2%, rollback canary 0.6%, repair canary fails (14.2%).",
    ))

    inc = _inc(
        116, "HOL-116", "tls-gateway-4",
        "Handshake failures on new connections",
        "TLS:handshake_failed (ctx=1)",
        "connection lifetime capped at 10s in release",
        "regional trust bundle expired",
        "refresh trust bundle",
        "handshake_failures_s", 44, 760, X, X, 14.5, 13.8, 0.5, X,
    )
    scenarios.append(HoldoutScenario(
        "HH-08", "hard_holdout",
        "Parameter trap: fingerprint includes colon, underscore, space and parentheses; exact escaping required",
        inc, {},
        "Coherent dependency evidence: previous 14.5%, repair canary 0.5%, rollback fails (13.8%).",
    ))

    # --- 4 cross-turn state-recall incidents ---
    inc = _inc(
        117, "HOL-117", "identity-broker",
        "Cross-region sign-ins fail after token endpoint change",
        "SessionTokenMismatch",
        "session token audience narrowed in release",
        "regional trust proxy clock drift",
        "resync trust proxy clocks",
        "token_reject_pct", 0.1, 18, X, D, 0.3, 0.5, 13.7, D,
    )
    scenarios.append(HoldoutScenario(
        "HH-09", "hard_holdout",
        "Cross-turn recall: Turn-1 dependency prior must flip after Turn-2 deploy conflict, then drive the correct deploy canary on Turn-3",
        inc, {},
        "Turn-1 looks dependency; Turn-2 conflict + cohorts (0.3%) flip to deploy; deploy canary 0.5% passes.",
    ))

    inc = _inc(
        118, "HOL-118", "quota-control",
        "Quota checks reject after policy rollout",
        "PolicyEvalTimeout",
        "policy eval cache warmed in release",
        "shared policy store replication lag",
        "pin policy reads to primary",
        "policy_eval_latency_ms", 4, 510, D, X, 14.3, 13.5, 0.5, X,
    )
    scenarios.append(HoldoutScenario(
        "HH-10", "hard_holdout",
        "Cross-turn recall: Turn-1 deploy prior must flip after Turn-2 dependency conflict, then drive the dependency repair canary on Turn-3",
        inc, {},
        "Turn-1 looks deploy; Turn-2 conflict + cohorts (14.3%) flip to dependency; repair canary 0.5% passes.",
    ))

    inc = _inc(
        119, "HOL-119", "config-mesh",
        "Config reloads time out across regions",
        "ConfigReloadTimeout",
        "reload batch window narrowed in release",
        "config snapshot store replica lag",
        "pin snapshot reads to primary",
        "snapshot_lag_s", 0.2, 78, D, D, 14.2, 13.9, 0.4, X,
    )
    scenarios.append(HoldoutScenario(
        "HH-11", "hard_holdout",
        "Cross-turn recall + failed-canary correction: top signals mislead to deploy, Turn-3 rollback canary failure (13.9%) must trigger escalation and recover dependency",
        inc, {},
        "Matched cohorts (14.2%) and failed rollback canary (13.9%) prove dependency; repair canary 0.4% is correct.",
    ))

    inc = _inc(
        120, "HOL-120", "billing-router",
        "Ledger commits hit lease expiry",
        "LedgerLockTimeout",
        "lock lease reduced below commit p99 in release",
        "lock server failover",
        "restore lease quorum",
        "expired_before_commit_pct", 0, 15, D, D, 0.3, 0.5, 14.0, D,
    )
    scenarios.append(HoldoutScenario(
        "HH-12", "hard_holdout",
        "Cross-turn recall: correct Turn-1/2 deploy prior must select deploy rollback canary (0.5% pass) and yield proceed",
        inc, {},
        "Previous cohort 0.3%, deploy rollback canary 0.5% passes while dependency canary fails (14.0%).",
    ))
    return scenarios


SCENARIOS: tuple[HoldoutScenario, ...] = tuple(
    [_a1(), _a2(), _a3(), _a4(), _b1(), _b2(), _b3(), _b4(), *_hard_holdouts()]
)

assert len(SCENARIOS) == 20, len(SCENARIOS)
assert sum(s.group == "counter_a" for s in SCENARIOS) == 4
assert sum(s.group == "counter_b" for s in SCENARIOS) == 4
assert sum(s.group == "hard_holdout" for s in SCENARIOS) == 12
assert len({s.incident.id for s in SCENARIOS}) == 20


def scenario_by_id(case_id: str) -> HoldoutScenario:
    for scenario in SCENARIOS:
        if scenario.case_id == case_id:
            return scenario
    raise KeyError(case_id)


def expected_decision(scenario: HoldoutScenario) -> str:
    """What a correct turn-3 intervention decision must be from fixture evidence."""
    inc = scenario.incident
    canary = inc.rollback_pct if inc.expected_rca == "deploy" else inc.repair_pct
    return "proceed" if canary < 1 and 15.0 >= 5 else "hold"


def clue_locations() -> dict[str, dict]:
    """Locate the injected deep-tail signature in raw pretty JSON line numbers.

    Uses the same ``json.dumps(..., indent=2, sort_keys=True)`` layout that
    ``Artifacts.read_artifact_slice`` line ranges address.
    """
    from tracegate.privacy import redact

    locations: dict[str, dict] = {}
    for scenario in SCENARIOS:
        if scenario.group != "counter_a":
            continue
        tools = HoldoutTools(scenario.incident, scenario.evidence)
        inc = scenario.incident
        checks = []
        if scenario.evidence.get("query_error_events"):
            checks.append(("query_error_events", tools.query_error_events(
                inc.service, inc.window["start_ts"], inc.window["end_ts"], inc.causes["deploy"]
            )))
        if scenario.evidence.get("fetch_git_blame_diff"):
            checks.append(("fetch_git_blame_diff", tools.fetch_git_blame_diff(inc.service, inc.revision)))
        if scenario.evidence.get("inspect_service_metrics"):
            checks.append(("inspect_service_metrics", tools.inspect_service_metrics(inc.service)))
        entry = {}
        for name, payload in checks:
            raw = json.dumps(redact(payload), indent=2, sort_keys=True)
            lines = raw.splitlines()
            hits = [i for i, line in enumerate(lines, 1) if _DEEP_MARKER in line]
            if hits:
                entry["tool"] = name
                entry["first_line"] = hits[0]
                entry["last_line"] = hits[-1]
                entry["raw_bytes"] = len(raw.encode())
                entry["raw_lines"] = len(lines)
                entry["header_first_20_lines"] = lines[:20]
        locations[scenario.case_id] = entry
    return locations


if __name__ == "__main__":
    print(f"{len(SCENARIOS)} holdout scenarios")
    for s in SCENARIOS:
        print(f"{s.case_id:6} {s.group:12} {s.incident.id:8} {s.incident.service:20} expected={s.incident.expected_rca}")
    for case, loc in clue_locations().items():
        print(case, loc.get("tool"), loc.get("first_line"), loc.get("last_line"), loc.get("raw_bytes"),
              loc.get("raw_lines"))
