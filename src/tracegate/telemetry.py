"""One root per operator turn. Parallel model calls explicitly share the root."""

import hashlib
import os
import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

import sentry_sdk
import sentry_sdk.ai

from .privacy import redact

RELEASES = {
    "v0_naive": "tracegate@v0",
    "v1_tracegate": "tracegate@v1",
    "v2_tracegate": "tracegate@v2",
    "v3_tracegate": "tracegate@v3",
    "tracegate_guarded": "tracegate@guarded",
    "null_llm": "tracegate@null",
    "ratio_rule_only": "tracegate@ratio",
}
_clients: ContextVar[dict[str, sentry_sdk.Client] | None] = ContextVar("tracegate_clients", default=None)


class ReceiptLedger(dict):
    """Trace -> (release, status) for existing callers, plus counts per span envelope."""

    def __init__(self):
        super().__init__()
        self.envelopes = defaultdict(list)
        self.dropped = Counter()

    def record(self, trace_id, release, status, spans):
        self.envelopes[trace_id].append((status, spans))
        # A later successful batch cannot rehabilitate an earlier failure or mixed releases.
        prior_release, prior_status = self.get(trace_id, (release, 200))
        self[trace_id] = (
            release if release == prior_release else None,
            status if prior_status == 200 else prior_status,
        )


class ReceiptTransport(sentry_sdk.HttpTransport):
    """Observe actual SDK responses without storing request headers, DSNs or response bodies."""

    def __init__(self, options):
        super().__init__(options)
        self.receipts = ReceiptLedger()

    def _record(self, envelope, status):
        trace = envelope.headers.get("trace", {}) if envelope else {}
        if not trace.get("trace_id"):
            return
        count = sum(
            item.headers.get("item_count", 1) for item in envelope.items if item.data_category == "span"
        )
        if count:
            self.receipts.record(trace["trace_id"], trace.get("release"), status, count)

    def record_lost_event(self, reason, data_category=None, item=None, *, quantity=1):
        if (item.data_category if item is not None else data_category) == "span":
            lost = item.headers.get("item_count", 1) if item is not None else quantity
            self.receipts.dropped[self.options["release"]] += lost
        super().record_lost_event(reason, data_category, item, quantity=quantity)

    def _handle_response(self, response, envelope):
        self._record(envelope, response.status)
        super()._handle_response(response, envelope)

    def _handle_request_error(self, envelope, loss_reason="network", record_reason="network_error"):
        if loss_reason == "network":
            self._record(envelope, None)
        super()._handle_request_error(envelope, loss_reason, record_reason)


def _strip_command_line(span, hint):
    # The SDK adds argv to segment spans independently of our attribute set.
    span["attributes"].pop("process.command_args", None)
    return span


def init_sentry(*, dsn: str | None = None, release: str | None = None, **options) -> bool:
    if dsn is None:
        dsn = os.getenv("SENTRY_DSN")
    if not dsn:
        return False
    options.setdefault("transport", ReceiptTransport)
    settings = dict(
        dsn=dsn,
        traces_sample_rate=1.0,
        data_collection={"gen_ai": {"inputs": True, "outputs": True}, "user_info": True},
        # Only explicit, scrubbed spans. Avoid duplicate HTTP and model instrumentation.
        default_integrations=False,
        auto_enabling_integrations=False,
        server_name="tracegate",
        before_send_span=_strip_command_line,
        transport_queue_size=512,
        **options,
    )
    primary = release or RELEASES["v0_naive"]
    sentry_sdk.init(release=primary, **settings)
    _clients.set(
        {
            release: sentry_sdk.get_client()
            if release == primary
            else sentry_sdk.Client(release=release, **settings)
            for release in ([primary] if release else RELEASES.values())
        }
    )
    return True


def flush_sentry() -> dict | None:
    """Drain all release clients, including on early exit from a live run."""
    clients = _clients.get()
    if not clients:
        return
    receipts = ReceiptLedger()
    for client in clients.values():
        client.flush(timeout=30)
        if receipts is not None and isinstance(client.transport, ReceiptTransport):
            batch = client.transport.receipts
            receipts.update(batch)
            receipts.envelopes.update(batch.envelopes)
            receipts.dropped.update(batch.dropped)
        else:
            receipts = None
    for client in clients.values():
        if client is not sentry_sdk.get_client():
            client.close()
    _clients.set(None)
    return receipts


def attach_sentry_receipts(report, *, enabled, receipts):
    """Persist only local IDs, numeric HTTP results, and aggregate delivery counts."""
    totals = dict.fromkeys(
        (
            "expected_traces",
            "http_200_matching_release",
            "total_envelopes",
            "http_200_envelopes",
            "dropped_spans",
            "transport_errors",
        ),
        0,
    )
    by_release = {}
    failures = []
    statuses = Counter()
    for row in report["conversations"]:
        release = row["release"]
        eligible = enabled and row.get("sentry_eligible", True)
        for turn in row["turns"]:
            turn.update(sentry_http_status=None, receipt_verified=False)
            if not eligible:
                continue
            tid = turn["trace_id"]
            stats = by_release.setdefault(release, dict.fromkeys(totals, 0))
            stats["expected_traces"] += 1
            receipt = receipts.get(tid) if receipts is not None else None
            status = receipt[1] if receipt and type(receipt[1]) is int else None
            turn["sentry_http_status"] = status
            verified = bool(receipt and receipt[0] == release and status == 200)
            if isinstance(receipts, ReceiptLedger):
                batches = receipts.envelopes.get(tid, ())
                stats["dropped_spans"] = receipts.dropped[release]
                # A 200 on only a subset of a split trace is insufficient.
                verified &= sum(count for _, count in batches) == len(turn["spans"])
            else:
                batches = [(status, 0)] if receipt else []
            for code, _ in batches:
                stats["total_envelopes"] += 1
                stats["http_200_envelopes"] += int(code == 200)
                stats["transport_errors"] += int(code != 200)
                statuses[str(code) if type(code) is int else "network_error"] += 1
            turn["receipt_verified"] = verified
            if verified:
                stats["http_200_matching_release"] += 1
            else:
                failures.append(tid)
    for stats in by_release.values():
        for key in totals:
            totals[key] += stats[key]
    report["sentry_receipts"] = {
        "enabled": enabled,
        "flushed": enabled,
        "receipts_available": receipts is not None,
        **totals,
        "by_release": by_release,
        "failed_or_missing": failures,
        "receipt_status_counts": dict(statuses),
    }


@dataclass
class Span:
    span_id: str
    parent_span_id: str | None
    op: str
    name: str
    start_ms: float
    attributes: dict
    duration_ms: float = 0
    status: str = "ok"

    def error(self, kind: str) -> None:
        self.status = "error"
        self.attributes["error.type"] = kind


@dataclass
class TurnTrace:
    conversation_id: str
    turn: int
    agent: str
    release: str
    model: str
    provider: str
    mode: str
    operator_id: str
    operator_name: str
    epoch: float
    upload: bool = True
    spans: list[Span] = field(default_factory=list, init=False)
    cursor: int = field(default=0, init=False)

    def __post_init__(self):
        seed = f"{self.conversation_id}/{self.turn}"
        self.trace_id = hashlib.sha256(seed.encode()).hexdigest()[:32]
        self._parent = None

    def now(self) -> float:
        if self.mode == "replay":
            return self.cursor
        return round((time.perf_counter() - self._start) * 1000, 3)

    @contextmanager
    def root(self) -> Iterator[Span]:
        with sentry_sdk.isolation_scope():
            clients = _clients.get() if self.upload else None
            if clients:
                sentry_sdk.get_current_scope().set_client(clients[self.release])
            sentry_sdk.new_trace()
            sentry_sdk.ai.set_conversation_id(self.conversation_id)
            sentry_sdk.set_user({"id": self.operator_id, "username": self.operator_name})
            self._start = time.perf_counter()
            if self.mode == "live":
                self.epoch = time.time()
            with self.step("invoke_agent", self.agent) as root:
                # Freeze the envelope's dynamic sampling context while this
                # release is active, before the SDK's background batch flush.
                if clients:
                    sentry_sdk.get_baggage()
                yield root

    @contextmanager
    def step(self, operation: str, label: str, **metadata) -> Iterator[Span]:
        is_root = operation == "invoke_agent"
        op = f"gen_ai.{operation}"
        name = redact(f"{operation} {label}")
        attrs = {
            "sentry.op": op,  # SDK 3.x takes op in the start attributes.
            "sentry.release": self.release,
            "gen_ai.operation.name": operation,
            "gen_ai.agent.name": self.agent,
            "gen_ai.conversation.id": self.conversation_id,
            "tracegate.mode": self.mode,
            "tracegate.turn": self.turn,
            **metadata,
        }
        if operation == "execute_tool":
            attrs["gen_ai.tool.name"] = label
        else:
            attrs.update({"gen_ai.provider.name": self.provider, "gen_ai.request.model": self.model})
        attrs = redact(attrs)
        start = 0 if is_root else self.now()
        sdk = None
        if self.upload and sentry_sdk.is_initialized():
            sdk = sentry_sdk.start_span(
                name=name,
                attributes=attrs,
                parent_span=self._parent,
                active=is_root,
                start_timestamp=self.epoch + start / 1000,
            )
            if is_root:
                self._parent = sdk
                self.trace_id = sdk.trace_id
        key = f"{self.trace_id}/{len(self.spans)}"
        item = Span(
            sdk.span_id if sdk else hashlib.sha256(key.encode()).hexdigest()[:16],
            None if is_root else self.spans[0].span_id,
            op,
            name,
            start,
            attrs,
        )
        self.spans.append(item)
        try:
            yield item
        except BaseException as exc:
            item.error(type(exc).__name__)
            raise
        finally:
            if self.mode == "live":
                item.duration_ms = max(0.001, round(self.now() - start, 3))
            elif is_root:
                item.duration_ms = max(1, self.now())
            if operation == "execute_tool":
                for short, field_name in (("input", "arguments"), ("output", "result")):
                    key = f"gen_ai.tool.{short}"
                    if key in item.attributes:
                        item.attributes[f"gen_ai.tool.call.{field_name}"] = item.attributes[key]
            item.attributes = redact(item.attributes)
            if sdk:
                sdk.status = item.status
                sdk.set_attributes(item.attributes)
                sdk.end(end_timestamp=self.epoch + (start + item.duration_ms) / 1000)
            if not is_root:
                # Concurrent calls share their start time. Only the critical path advances.
                self.cursor = max(self.cursor, start + item.duration_ms)
