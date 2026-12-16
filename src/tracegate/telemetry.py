"""One root per operator turn. Parallel model calls explicitly share the root."""

import hashlib
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import sentry_sdk
import sentry_sdk.ai

from .privacy import redact


def _strip_command_line(span, hint):
    # The SDK adds argv to segment spans independently of our attribute set.
    span["attributes"].pop("process.command_args", None)
    return span


def init_sentry(**options) -> bool:
    dsn = os.getenv("SENTRY_DSN") or None
    if not dsn:
        return False
    sentry_sdk.init(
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
    return True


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
    model: str
    provider: str
    mode: str
    operator_id: str
    operator_name: str
    epoch: float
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
            sentry_sdk.new_trace()
            sentry_sdk.ai.set_conversation_id(self.conversation_id)
            sentry_sdk.set_user({"id": self.operator_id, "username": self.operator_name})
            self._start = time.perf_counter()
            if self.mode == "live":
                self.epoch = time.time()
            with self.step("invoke_agent", self.agent) as root:
                yield root

    @contextmanager
    def step(self, operation: str, label: str, **metadata) -> Iterator[Span]:
        is_root = operation == "invoke_agent"
        op = f"gen_ai.{operation}"
        name = redact(f"{operation} {label}")
        attrs = {
            "sentry.op": op,  # SDK 3.x takes op in the start attributes.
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
        if sentry_sdk.is_initialized():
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
