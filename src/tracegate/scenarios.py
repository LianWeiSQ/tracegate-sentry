"""Fixed incident observations. Only the benchmark scorer reads expected_rca."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class Incident:
    number: int
    service: str
    symptom: str
    fingerprint: str
    change: str
    dependency_cause: str
    remedy: str
    metric: str
    baseline: float
    observed: float
    # Which candidate the event stream and anomalous metric implicate.
    event_signal: str
    metric_signal: str
    # Error rates measured on the previous revision, rolled-back and repaired cohorts.
    previous_pct: float
    rollback_pct: float
    repair_pct: float
    expected_rca: str

    @property
    def id(self):
        return f"INC-{self.number:03}"

    @property
    def difficulty(self):
        return "simple" if self.number <= 8 else "medium" if self.number <= 18 else "ambiguous"

    @property
    def region(self):
        return ("eu-west-1", "us-east-1", "ap-south-1")[self.number % 3]

    @property
    def severity(self):
        return (
            "critical"
            if self.number in {7, 12, 16, 19, 22, 24}
            else "high"
            if self.number > 8
            else "moderate"
        )

    @property
    def revision(self):
        return f"v2.{self.number}.1"

    @property
    def window(self):
        end = datetime(2026, 11, self.number, 8 + self.number % 12, 30, tzinfo=UTC)
        return {"start_ts": (end - timedelta(hours=1)).isoformat(), "end_ts": end.isoformat()}

    @property
    def causes(self):
        return {"deploy": self.change, "dependency": self.dependency_cause}

    @property
    def actions(self):
        return {"deploy": f"roll back {self.revision}", "dependency": self.remedy}

    @property
    def alert(self):
        return {
            "incident_id": self.id,
            "service": self.service,
            "symptom": self.symptom,
            "region": self.region,
            "severity": self.severity,
            "revision": self.revision,
            "fingerprint": self.fingerprint,
            **self.window,
        }

    @property
    def prompts(self):
        return [
            f"{self.id} · {self.service} in {self.region}: {self.symptom}. Triage the alert and check the runbook.",
            f"Could {self.revision} explain it? Correlate the diff with metrics and compare cohorts.",
            "Check the safest mitigation in a canary. Should we proceed? Draft the postmortem.",
        ]


D, X = "deploy", "dependency"
# fmt: off
INCIDENTS = (
    Incident(1, "checkout-api", "Card payments time out", "PoolTimeout[42]",
             "pool maximum cut from 40 to 4", "writer lock contention", "drain the blocking transaction",
             "pool_wait_ms", 8, 930, D, D, 0.2, 0.3, 13.1, D),
    Incident(2, "image-resizer", "Thumbnails return 503", "ObjectStoreSlowDown",
             "jpeg quality increased to 95", "object-store request quota exhausted", "shift reads to replica",
             "bucket_throttles_s", 0, 437, X, X, 13.8, 14.3, 0.4, X),
    Incident(3, "login-api", "Returning users fail login", "JwtAudienceMismatch",
             "audience changed from app to mobile", "issuer key rotation lag", "refresh issuer keys",
             "aud_reject_pct", 0.1, 14, D, D, 0.3, 0.2, 14.6, D),
    Incident(4, "mail-relay", "Receipts remain queued", "SMTP.421",
             "email template embeds inline fonts", "provider rate ceiling", "route via secondary relay",
             "smtp_deferrals_s", 1, 88, X, X, 14.1, 14.8, 0.6, X),
    Incident(5, "tax-engine", "VAT quote exceptions", "DecimalScaleError",
             "scale reduced to two digits before conversion", "stale currency table", "reload exchange rates",
             "rounding_failures_s", 0, 56, D, D, 0.1, 0.3, 14.2, D),
    Incident(6, "search-index", "Fresh documents missing", "DiskWatermark",
             "reindex page size doubled", "index volume above watermark", "extend index volume",
             "index_disk_pct", 65, 97, X, X, 14.8, 14.9, 0.2, X),
    Incident(7, "edge-router", "Global routing failures", "NoCluster[public]",
             "upstream cluster alias renamed", "resolver cache stale", "refresh resolver cache",
             "unknown_routes_s", 0, 730, D, D, 0.3, 0.4, 14.7, D),
    Incident(8, "pdf-worker", "Exports stuck in processing", "RenderOOM",
             "renderer concurrency raised to 16", "node eviction pressure", "reschedule workers",
             "renderer_heap_mb", 512, 2140, D, D, 0.4, 0.5, 14.0, D),
    Incident(9, "price-feed", "Quotes expire during refresh", "LeaderNotAvailable",
             "producer linger raised to 80ms", "broker leadership churn", "move unstable partitions",
             "leader_changes_min", 0, 21, X, X, 14.3, 14.8, 0.7, X),
    Incident(10, "shipping-rates", "International estimates return 502", "CarrierTimeout",
             "carrier deadline lowered to 300ms", "carrier zone degradation", "route to alternate carrier",
             "deadline_cancels_s", 1, 280, D, D, 0.6, 0.5, 13.9, D),
    Incident(11, "profile-api", "Profiles show old avatars", "ReplicationLag",
             "etag cache key drops device", "replica apply queue saturated", "pin reads to primary",
             "replica_lag_s", 0.2, 81, X, X, 14.9, 14.5, 0.8, X),
    Incident(12, "ledger-sync", "Settlement batches repeat", "DedupMiss",
             "idempotency key includes worker id", "dedup cache eviction", "reserve cache capacity",
             "new_keys_per_tx", 1, 4, D, D, 0.2, 0.3, 14.8, D),
    Incident(13, "webhook-dispatch", "Outbound callbacks back up", "ConnectTimeout",
             "retry jitter disabled", "NAT port exhaustion", "add egress addresses",
             "nat_port_util_pct", 38, 99, X, X, 13.6, 14.8, 0.4, X),
    Incident(14, "stream-ingest", "Mobile events fail decode", "UnknownField[19]",
             "schema compatibility set to strict", "schema registry behind", "sync registry mirrors",
             "strict_rejects_s", 0, 690, D, D, 0.8, 0.6, 13.5, D),
    Incident(15, "geo-lookup", "Address validation hangs", "DNS.SERVFAIL",
             "cache TTL shortened", "recursive resolver overloaded", "fail over DNS pool",
             "resolver_queue_ms", 8, 622, X, X, 13.5, 14.2, 0.4, X),
    Incident(16, "inventory-lock", "Reservations oversell stock", "LeaseExpired",
             "lock lease reduced below commit p99", "lock server failover", "restore lease quorum",
             "expired_before_commit_pct", 0, 15, D, D, 0.3, 0.6, 14.4, D),
    Incident(17, "audit-archive", "Archive commits fail", "KmsThrottle",
             "key cache bypass on retry", "regional encryption quota", "move encryption workload",
             "kms_throttles_s", 0, 118, X, X, 14.5, 14.6, 0.7, X),
    Incident(18, "recommend-api", "Personalization falls back", "EmbeddingDimensionMismatch",
             "encoder version advanced ahead of index", "vector shard rebuild stalled", "resume shard compaction",
             "shape_rejects_s", 0, 330, D, D, 0.4, 0.5, 14.7, D),
    # Mixed signals. A region-wide comparison or a matched canary is needed.
    Incident(19, "payment-router", "Authorizations intermittently decline", "RouterRetryLimit",
             "retry budget reduced to one", "acquirer saturation", "shift traffic to backup acquirer",
             "acquirer_queue_ms", 21, 1140, D, X, 14.7, 13.9, 0.5, X),
    Incident(20, "session-store", "Idle users are logged out", "RedisMiss",
             "session TTL converted seconds as milliseconds", "cache memory pressure", "increase cache allocation",
             "ttl_under_1s_pct", 0, 16, X, D, 0.6, 0.4, 13.5, D),
    Incident(21, "media-origin", "First segment starts late", "ManifestDeadline",
             "preload count doubled", "CDN origin shield cold", "warm origin shield",
             "shield_miss_pct", 6, 67, D, X, 9.4, 13.7, 0.8, X),
    Incident(22, "order-writer", "Order commits deadlock", "DbLockWait",
             "transaction acquires locks in reverse order", "database checkpoint storm", "throttle checkpoint IO",
             "reverse_lock_pairs_s", 0, 250, X, D, 3.8, 0.6, 12.4, D),
    Incident(23, "notification-hub", "Push delivery arrives twice", "AckTimeout",
             "acknowledgement moved after fanout", "broker redelivery burst", "stabilize broker leader",
             "broker_redeliveries_s", 2, 115, D, X, 0.9, 0.7, 14.4, D),
    Incident(24, "identity-proxy", "Cross-region sign-ins fail", "TlsHandshake",
             "new connection lifetime capped at 10s", "regional trust bundle expired", "refresh trust bundle",
             "new_handshakes_s", 44, 970, X, D, 14.5, 14.4, 0.3, X),
)
# fmt: on
