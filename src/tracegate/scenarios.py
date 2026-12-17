"""Authored incident snapshots, not production traces. Ground truth stays with the scorer.

Each service has a code change, a runtime setting, a remote peer and a local
resource. Cohort rates describe traffic mix, not a randomized experiment.
"""

from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta

CATEGORIES = ("deploy", "dependency", "config", "capacity")


@dataclass(frozen=True)
class Alert:
    number: int
    service: str
    symptom: str
    fingerprint: str
    # Keep overrides when Incident.public() and Observation.alert_only() remove private fields.
    prompt_overrides: tuple[str, str, str] | None = field(default=None, kw_only=True)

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
        return "critical" if self.number in {7, 12, 16, 19, 22, 24} else "high"

    @property
    def revision(self):
        return f"v2.{self.number}.1"

    @property
    def window(self):
        end = datetime(2026, 11, self.number, 8 + self.number % 12, 30, tzinfo=UTC)
        return {"start_ts": (end - timedelta(hours=1)).isoformat(), "end_ts": end.isoformat()}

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
    def prompts(self) -> tuple[str, str, str]:
        if self.prompt_overrides is not None:
            return self.prompt_overrides
        return (
            f"Triage {self.symptom} in {self.region}. Identify a provisional suspect.",
            f"Correlate the stack, {self.revision} diff, runtime settings and resource metrics.",
            "Check a scoped mitigation. Recommend proceed or hold and draft the postmortem.",
        )


@dataclass(frozen=True)
class Observation(Alert):
    file: str
    before: str
    after: str
    flag: str
    flag_change: str
    upstream: str
    pool: str
    exception: str
    metric: str
    previous_pct: float
    current_pct: float
    samples: int
    canary_rates: tuple[float, float, float, float]  # same order as CATEGORIES
    risk: str
    # Optional drill schedule. Neither timestamps nor scope are derived from the assessment label.
    deploy_age_min: int = field(default=15, kw_only=True)
    reload_age_min: int = field(default=13, kw_only=True)
    onset_age_min: int = field(default=12, kw_only=True)
    deploy_region: str | None = field(default=None, kw_only=True)

    def alert_only(self):
        return Alert(**{f.name: getattr(self, f.name) for f in fields(Alert)})


@dataclass(frozen=True)
class Incident(Observation):
    expected_rca: str
    culprit_target: str
    expected_decision: str

    def public(self):
        return Observation(**{f.name: getattr(self, f.name) for f in fields(Observation)})


# Explicit assessment labels are deliberately independent of canary validation code.
# fmt: off
INCIDENTS = (
    Incident(1, "checkout-api", "Refunds hit a type error", "TypeError[refund]",
        "billing/refund.py", "return cents / 100", "return cents / '100'", "REFUND_LOG", "info -> debug",
        "bank-gw", "payment-workers", "unsupported operand types for /: int and str at refund total",
        "100% of integer-cent refunds fail on changed line, bank 2xx, workers 35% busy",
        9, 12, 2100, (0.3, 11, 9, 10), "", "deploy", "billing/refund.py", "proceed"),
    Incident(2, "image-resizer", "Thumbnails return 503", "StoreSlowDown",
        "image/resize.py", "quality=92", "quality=95", "JPEG_STATS", "off -> on", "object-store",
        "image-workers", "GET object-store/original returned 503 SlowDown before decoder ran",
        "object-store 503 also from independent CLI; idle image workers 63%",
        3, 10, 1500, (7, 0.4, 10, 4), "", "dependency", "object-store", "proceed"),
    Incident(3, "login-api", "Returning users cannot sign in", "InvalidAudience",
        "auth/check.py", "log(user.id)", "log(user.hash)", "JWT_AUDIENCE", "app -> mobile", "id-issuer",
        "auth-workers", "signature valid, claim aud=app rejected, expected mobile",
        "same token succeeds in shadow with old JWT_AUDIENCE, issuer reachable, queue empty",
        6, 10, 2800, (8, 12, 0.2, 7), "active sessions may be invalidated, security review pending",
        "config", "JWT_AUDIENCE", "hold"),
    Incident(4, "mail-relay", "Receipts stuck in queue", "QueueFull",
        "mail/send.py", "title='Receipt'", "title='Your receipt'", "TRACE_LEVEL", "warn -> info",
        "smtp-edge", "delivery-slots", "timeout acquiring local delivery-slots semaphore before SMTP",
        "delivery-slots active 128/128, backlog grows 80/s, SMTP ping normal; incoming volume tripled",
        9, 10, 2400, (9, 8, 10, 4.2), "", "capacity", "delivery-slots", "hold"),
    Incident(5, "tax-engine", "VAT quotes lose precision", "QuantizeError",
        "rates/convert.py", "scale(amount * fx)", "scale(amount) * fx", "RATE_LOG", "info -> warn",
        "fx-feed", "decimal-pool", "expected rounded conversion, observed 13.0007 in final invoice",
        "old function matches reference on same FX snapshot; no queue lag",
        3, 10, 1200, (0.5, 7, 9, 4), "", "deploy", "rates/convert.py", "proceed"),
    Incident(6, "search-index", "Fresh documents missing", "NoSpace",
        "search/load.py", "sort_by='id'", "sort_by='time'", "TRACE_BATCH", "10 -> 15",
        "catalog", "index-volume", "OSError 28 writing segment to index-volume",
        "index-volume free bytes 0, compaction stalled, catalog requests succeed",
        6, 10, 90, (10, 9, 8, 0.2), "", "capacity", "index-volume", "hold"),
    Incident(7, "edge-router", "Routing failures", "UnknownCluster",
        "proxy/route.py", "stats.incr('req')", "stats.incr('request')", "ROUTE_ALIAS", "public -> pub",
        "discovery", "edge-sockets", "route table lookup for pub failed, registered key public",
        "discovery reports public in all zones, zero socket waits, failure after runtime reload",
        9, 10, 3400, (7, 8, 0.8, 6), "", "config", "ROUTE_ALIAS", "proceed"),
    Incident(8, "pdf-worker", "Report fonts missing", "FontFetch",
        "pdf/layout.py", "margin=3", "margin=4", "HEADER_FONT", "bold -> regular", "font-origin",
        "render-workers", "font-origin returned HTTP 502 for all families including unchanged fonts",
        "external probe confirms 502 on font-origin, memory utilization 40%",
        9, 12, 2500, (3, 0.6, 9, 8), "", "dependency", "font-origin", "proceed"),
    Incident(9, "price-feed", "Quotes expire", "NotLeader",
        "feed/producer.py", "flush(25)", "flush(20)", "PRODUCER_TAG", "A -> B", "quote-broker",
        "producer-threads", "remote quote-broker replied NotLeader; retry metadata expired",
        "leader changes 32/min before release across multiple clients, thread usage 60%",
        6, 10, 2400, (8, 3.3, 10, 2), "", "dependency", "quote-broker", "hold"),
    Incident(10, "shipping-rates", "International estimates time out", "DeadlineExceeded",
        "rates/carrier.py", "memo.update(data)", "memo.update(data.copy())", "CARRIER_TIMEOUT_MS",
        "2500 -> 250", "carrier-gw", "quote-slots", "client cancelled at precisely 250ms",
        "carrier-gw unchanged p99=410ms, no slot waits; reload moved deadline below normal p50",
        3, 10, 2000, (5, 2, 0.2, 8), "", "config", "CARRIER_TIMEOUT_MS", "proceed"),
    Incident(11, "profile-api", "Avatars appear stale", "LagLimit",
        "profile/read.py", "cache.refresh()", "cache.refresh(force=False)", "IMAGE_MODE", "auto -> webp",
        "profile-primary", "replica-io", "replica apply queue failed freshness check",
        "local replica-io IOPS 100% for 30 min, apply lag 91s, primary ack 4ms",
        9, 12, 1600, (11, 7, 8, 0.1), "", "capacity", "replica-io", "proceed"),
    Incident(12, "ledger-sync", "Transactions repeat", "DedupMiss",
        "ledger/key.py", "return txn.id", "return txn.id + worker", "LEDGER_TRACE", "false -> true",
        "key-cache", "sync-jobs", "same transaction sent twice under different worker keys",
        "distinct keys per transaction 4 instead of 1, stable cache hits on same key, slots available",
        9, 10, 7000, (0.1, 5, 8, 9), "balances not reconciled", "deploy", "ledger/key.py", "hold"),
    Incident(13, "webhook-dispatch", "Callbacks back up", "ConnectTimeout",
        "hooks/deliver.py", "jitter=20", "jitter=30", "TRACE_SAMPLE", "1 -> 2", "partner-edge",
        "nat-ports", "cannot assign requested local address during connect",
        "nat-ports occupied 65535/65535 before retry spike, partner-edge probes green",
        3, 10, 3100, (8, 4, 5, 0.7), "", "capacity", "nat-ports", "proceed"),
    Incident(14, "stream-ingest", "Mobile events rejected", "UnknownField[19]",
        "events/decode.py", "log(key)", "log(key, size)", "SCHEMA_STRICT", "false -> true", "registry",
        "reader-pool", "optional field rejected after runtime reload despite valid wire format",
        "registry synchronized; tolerant parser succeeds on same bytes, readers at 41%",
        9, 12, 70, (7, 1.3, 0.2, 8), "", "config", "SCHEMA_STRICT", "hold"),
    Incident(15, "geo-lookup", "Address lookup hangs", "DNS.SERVFAIL",
        "geo/query.py", "cache.ttl=90", "cache.ttl=80", "REGION_TAG", "a -> b", "resolver-east",
        "dns-sockets", "SERVFAIL response from resolver-east on uncached address",
        "independent dig fails against resolver-east before cache TTL change; alternate resolver healthy",
        9, 10, 2400, (4, 0.3, 8, 6), "", "dependency", "resolver-east", "proceed"),
    Incident(16, "inventory-lock", "Reservations oversell", "LeaseExpired",
        "stock/lock.py", "release_after(commit)", "release_before(commit)", "LOCK_TRACING", "0 -> 1",
        "lease-server", "lockers", "concurrent writers entered commit while lease already released",
        "release occurs 40ms ahead of transaction end only with changed function; server quorum stable",
        6, 10, 3400, (0.2, 6, 11, 8), "stock audit incomplete", "deploy", "stock/lock.py", "hold"),
    Incident(17, "audit-archive", "Archive commits fail", "KeyThrottle",
        "archive/upload.py", "cache.lookup(key)", "cache.lookup(key, refresh=False)", "KEY_LOG", "off -> on",
        "kms-west", "crypto-pool", "HTTP 429 from kms-west on direct key lookup",
        "remote quotas exceeded even on external probe using unchanged clients, CPU idle",
        3, 10, 110, (3, 0.1, 4, 5), "", "dependency", "kms-west", "hold"),
    Incident(18, "recommend-api", "Fallback results", "DimensionMismatch",
        "rank/score.py", "record(count)", "record(count, batch)", "ENCODER_DIM", "256 -> 512",
        "vector-index", "rank-workers", "local encoder emits 512 values, index contract is 256",
        "index unchanged, mismatch starts during runtime flag reload, workers idle",
        6, 10, 2700, (8, 5, 0.3, 6), "", "config", "ENCODER_DIM", "proceed"),
    Incident(19, "payment-router", "Payments decline", "RouterRetryLimit",
        "pay/submit.py", "retries=2", "retries=1", "PAY_STATS", "off -> on", "acquirer",
        "request-slots", "local request-slots acquire timed out before any outbound attempts",
        "100% occupied for 12 min before revision; acquirer sandbox p99 stable even during retries",
        9, 10, 2700, (4, 2, 9, 0.6), "", "capacity", "request-slots", "proceed"),
    Incident(20, "session-store", "Sessions vanish", "RedisMiss",
        "sessions/store.py", "expire(seconds)", "expire(seconds // 1000)", "CACHE_SIZE", "4GB -> 6GB",
        "redis-zone", "cache-memory", "expiry recorded as zero for sessions with a 900 second lease",
        "memory rose to 80% but no evictions; shadow call with old conversion retains sessions",
        9, 12, 3400, (0.6, 10, 9, 4), "", "deploy", "sessions/store.py", "proceed"),
    Incident(21, "media-origin", "First segment delayed", "ManifestTimeout",
        "video/load.py", "prefetch=1", "prefetch=2", "MEDIA_LOG", "warn -> info", "origin-shield",
        "prefetch-slots", "timeout acquiring prefetch-slots before fetching first manifest",
        "worker queue saturated before release on traffic surge; shield warm and p95 8ms",
        6, 10, 2800, (3, 7, 9, 2.2), "", "capacity", "prefetch-slots", "hold"),
    Incident(22, "order-writer", "Order commits deadlock", "DbLockWait",
        "order/transaction.py", "lock(a, b)", "lock(b, a)", "DB_LOG", "off -> verbose", "orders-db",
        "sql-pool", "two transactions in circular wait, competing writer still takes a then b",
        "checkpoint spike ended before first failure; cycles reproduced with new function on idle DB",
        3, 10, 1700, (0.7, 8, 6, 3), "", "deploy", "order/transaction.py", "proceed"),
    Incident(23, "notification-hub", "Push delivered twice", "AckTimeout",
        "push/ack.py", "emit(metric)", "emit(metric, tag)", "ACK_TIMEOUT_MS", "1500 -> 15",
        "push-broker", "push-threads", "application cancels acknowledgement after 15ms then retries",
        "broker redelivery rises after reload, unchanged p95 ack 45ms, no thread starvation",
        9, 10, 1500, (10, 4, 0.2, 8), "duplicate sends still being reconciled", "config", "ACK_TIMEOUT_MS", "hold"),
    Incident(24, "identity-proxy", "Cross-region sign-ins fail", "TlsHandshake",
        "proxy/client.py", "lifetime=60", "lifetime=10", "TLS_DEBUG", "false -> true", "issuer-west",
        "tls-sessions", "peer issuer-west serves expired intermediate certificate on fresh connections",
        "independent openssl probe sees same expired chain; connection churn up but ample sockets",
        9, 12, 3600, (4, 0.4, 10, 7), "", "dependency", "issuer-west", "proceed"),
)
# fmt: on
