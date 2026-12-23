"""Conversation-local validation, once-only execution and bounded artifact reads.

Schemas are supplied by the host, never by a model. Use session() for native
Sentry spans, or Session directly when the host already instruments every call.
Prefer JSON tool results. Custom MCP objects fall back to model_dump(), instance
fields or text. A session is not durable idempotency storage. Pass idempotency
keys to remote write APIs as well.
"""

import hashlib
import inspect
import json
import re
from collections import Counter
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from threading import Lock

import sentry_sdk
import sentry_sdk.ai
from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model
from pydantic_core import PydanticSerializationError, to_jsonable_python

from .privacy import encode, redact


class GuardError(ValueError):
    """Safe to return to a model. No argument values or validator details."""


class InvalidArguments(GuardError):
    pass


class DuplicateCall(GuardError):
    pass


class WriteRetryBlocked(DuplicateCall):
    pass


class MCPToolError(GuardError):
    """An MCP result reported isError, even though the RPC completed."""


_session = ContextVar("tracegate_session", default=None)
_tool_id = ContextVar("tracegate_tool_id", default=None)


def propagation_headers() -> dict[str, str]:
    """Read the active SDK's trace context. Forward only to trusted services."""
    if not sentry_sdk.is_initialized():
        return {}
    headers = {"sentry-trace": sentry_sdk.get_traceparent(), "baggage": sentry_sdk.get_baggage()}
    return {key: value for key, value in headers.items() if value}


def inject_mcp_meta(params: Mapping | None) -> dict:
    """Return a new MCP params object. Never put tracing data in tool arguments."""
    if params is None:
        params = {}
    if not isinstance(params, Mapping):
        return {}
    meta = params.get("_meta")
    existing = dict(meta) if isinstance(meta, Mapping) else {}
    return {**params, "_meta": existing | propagation_headers()}


@contextmanager
def continue_from_mcp(params_or_headers, *, op="gen_ai.mcp_server", name="MCP server"):
    """Continue trusted MCP params or HTTP headers in an isolated server scope."""
    params = params_or_headers if isinstance(params_or_headers, Mapping) else {}
    incoming = params.get("_meta", params)
    headers = {
        key.lower(): value
        for key, value in (incoming if isinstance(incoming, Mapping) else {}).items()
        if isinstance(key, str) and key.lower() in ("sentry-trace", "baggage") and isinstance(value, str)
    }
    with sentry_sdk.isolation_scope():
        if "sentry-trace" in headers:
            sentry_sdk.continue_trace(headers)
        else:
            sentry_sdk.new_trace()
        # parent_span=None selects the incoming propagation context even if a
        # dispatcher span happens to be active in this process.
        with sentry_sdk.start_span(
            name=redact(name), attributes={"sentry.op": op}, parent_span=None
        ) as span:
            yield span


def prefix_hash_stable(previous, current) -> bool:
    """Compare ordered UTF-8 JSON for prior messages, independent of provider cache hits."""

    def digest(items):
        data = json.dumps(items, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(data.encode()).digest()

    return len(current) >= len(previous) and digest(previous) == digest(current[: len(previous)])


def wrap(fn, **options):
    """Shortcut for the current guard.session's wrap(), including async callers."""
    current = _session.get()
    if current is None:
        raise RuntimeError("Use guard.wrap inside guard.session or call Session.wrap directly")
    return current.wrap(fn, **options)


def attempt(fn, **kwargs):
    """Return a model-safe failure for a synchronous tool, propagating application exceptions."""
    try:
        return fn(**kwargs)
    except GuardError as exc:
        return {"error": type(exc).__name__, "hint": str(exc)}


class SliceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact_id: str = Field(pattern=r"^artifact://[0-9a-f]{64}$")
    key_or_line_range: str = Field(min_length=1, max_length=128)


def _contract(schema):
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        definition = schema.model_json_schema()

        def validate(args):
            if (
                schema.model_config.get("extra") != "allow"
                and args.keys() - definition["properties"].keys()
            ):
                raise InvalidArguments("Remove unexpected fields from the tool arguments.")
            try:
                return schema.model_validate(args, strict=True).model_dump()
            except ValidationError as exc:
                kind = exc.errors(include_input=False, include_context=False, include_url=False)[0]["type"]
                raise InvalidArguments(f"Check required fields, types and formats ({kind}).") from None

        return definition, validate

    from jsonschema import FormatChecker
    from jsonschema.validators import validator_for
    from referencing import Registry

    validator = validator_for(schema)
    validator.check_schema(schema)
    # No network resolution of external references.
    instance = validator(schema, format_checker=FormatChecker(), registry=Registry())

    def validate(args):
        error = next(instance.iter_errors(args), None)
        if error:
            raise InvalidArguments(f"Arguments violate the JSON Schema {error.validator} constraint.")
        return args

    return schema, validate


def messages(items):
    """Convert chat text to the GenAI input/output message representation."""
    return encode(
        redact(
            [
                {"role": m["role"], "parts": [{"type": "text", "content": m.get("content") or ""}]}
                for m in items
            ]
        )
    )


def _get(x, field):
    return x[field] if isinstance(x, dict) else getattr(x, field)


def _check_mcp_error(result):
    """Inspect the original object before a serializer can discard its status."""
    payload = result.get("result") if isinstance(result, Mapping) and "jsonrpc" in result else result
    flag = payload.get("isError") if isinstance(payload, Mapping) else getattr(payload, "isError", None)
    if flag is True or flag == 1 or (isinstance(flag, str) and flag.strip().lower() == "true"):
        raise MCPToolError("MCP tool reported an error.")


def _result_fallback(value):
    """Convert unknown MCP client types, including objects nested inside a result."""
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump()
        except Exception:
            # Third-party model adapters may require extra serialization context.
            pass
    try:
        return vars(value)
    except TypeError:
        return str(value)


def _issue_without_locals(event, hint):
    # SDK 3.1 attaches a caller stack (including unvalidated arguments in
    # locals) to messages by default unless an explicit threads field exists.
    event["threads"] = {"values": []}
    for key in ("request", "user", "extra", "breadcrumbs"):
        event.pop(key, None)
    return event


class Session:
    propagation_headers = staticmethod(propagation_headers)
    inject_mcp_meta = staticmethod(inject_mcp_meta)
    continue_from_mcp = staticmethod(continue_from_mcp)

    def __init__(
        self,
        conversation_id: str,
        agent_name: str = "agent",
        *,
        capture_content=False,
        max_artifact_bytes=8_388_608,
        emit_sentry_issue: bool = False,
    ):
        self.conversation_id = conversation_id
        self.trace_id = None
        self.agent_name = agent_name
        self.capture_content = capture_content
        if type(emit_sentry_issue) is not bool:
            raise TypeError("emit_sentry_issue must be a boolean")
        self.emit_sentry_issue = emit_sentry_issue
        self._issues = {}
        self.max_bytes = max_artifact_bytes
        self.tools = {}
        self.definitions = []
        self._artifacts = {}
        self._seen = Counter()
        self._returned_bytes = {}
        self._writes = set()
        self._lock = Lock()
        self._stats = Counter(
            tool_calls=0,
            rejected=0,
            errors=0,
            artifacts=0,
            stored_bytes=0,
            input_tokens=0,
            output_tokens=0,
            estimated_cost_usd=0.0,
        )
        self._active = False
        self._closed = False
        self.read_artifact_slice = self.wrap(
            self._slice,
            schema=SliceRequest,
            read_only=True,
            name="read_artifact_slice",
            compact_over_bytes=8192,
        )

    @contextmanager
    def _span(self, op, label, **attrs):
        if self._closed:
            raise RuntimeError("Guard session has ended")
        if not self._active or not sentry_sdk.is_initialized():
            yield attrs
            return
        attrs.update(
            {
                "sentry.op": "gen_ai." + op,
                "gen_ai.operation.name": op,
                "gen_ai.agent.name": self.agent_name,
                "gen_ai.conversation.id": self.conversation_id,
            }
        )
        # asyncio copies context variables by reference. Fork the SDK scope
        # before activation so parallel tools cannot inherit each other's span.
        with sentry_sdk.new_scope():
            span = sentry_sdk.start_span(
                name=redact(f"{op} {label}"), attributes=redact(attrs), active=True
            )
            if op == "invoke_agent":
                self.trace_id = span.trace_id
            try:
                yield attrs
            except BaseException as exc:
                span.status = "error"
                if attrs.get("guard.mcp_is_error") and hasattr(span, "set_status"):
                    span.set_status("internal_error")
                attrs["error.type"] = type(exc).__name__
                raise
            finally:
                span.set_attributes(redact(attrs))
                span.end()

    def _collect(self, side):
        if not self.capture_content or not self._active or not sentry_sdk.is_initialized():
            return False
        settings = sentry_sdk.get_client().options.get("data_collection") or {}
        return settings.get("gen_ai", {}).get(side, False) is True

    @contextmanager
    def chat(self, model, *, provider, inputs=(), previous_inputs=None, attempt=1):
        """Around a model call, set usage via usage.update(input_tokens=..., output_tokens=...,
        cached_tokens=..., estimated_cost_usd=..., output=...). Cached tokens are
        a subset of input tokens. Use only without automatic chat instrumentation.
        """
        usage = {}
        with self._span(
            "chat",
            model,
            **{
                "gen_ai.request.model": model,
                "gen_ai.provider.name": provider,
                "tracegate.attempt": attempt,
            },
        ) as attrs:
            if previous_inputs is not None:
                attrs["guard.prefix_hash_stable"] = prefix_hash_stable(previous_inputs, inputs)
            if self._collect("inputs"):
                attrs["gen_ai.input.messages"] = messages(inputs)
            yield usage
            counted = {k: usage.get(k, 0) for k in ("input_tokens", "output_tokens", "estimated_cost_usd")}
            cached = usage.get("cached_tokens")
            if type(cached) is int and 0 <= cached <= counted["input_tokens"]:
                attrs["gen_ai.usage.input_tokens.cached"] = cached
                counted["cached_tokens"] = cached
            with self._lock:
                self._stats.update(counted)
            attrs["gen_ai.usage.input_tokens"] = counted["input_tokens"]
            attrs["gen_ai.usage.output_tokens"] = counted["output_tokens"]
            attrs["gen_ai.usage.total_tokens"] = counted["input_tokens"] + counted["output_tokens"]
            attrs["tracegate.estimated_cost_usd"] = counted["estimated_cost_usd"]
            if self._collect("outputs"):
                attrs["gen_ai.output.messages"] = messages(
                    [{"role": "assistant", "content": usage.get("output")}]
                )

    def summary(self):
        with self._lock:
            stats = dict(self._stats)
        return {**stats, "total_tokens": stats["input_tokens"] + stats["output_tokens"]}

    def _compact(self, result, threshold, attrs):
        _check_mcp_error(result)
        try:
            data = to_jsonable_python(result)
        except PydanticSerializationError:
            # Direct g.wrap() users may also return custom MCP response objects.
            data = result = to_jsonable_python(result, fallback=_result_fallback)
            _check_mcp_error(data)
        raw = encode(redact(data)).encode()
        attrs["tracegate.raw_bytes"] = len(raw)
        if len(raw) > threshold:
            uri = "artifact://" + hashlib.sha256(raw).hexdigest()
            with self._lock:
                if uri not in self._artifacts:
                    if len(raw) + self._stats["stored_bytes"] > self.max_bytes:
                        raise GuardError("Conversation artifact budget exceeded.")
                    self._artifacts[uri] = json.loads(raw)
                    self._stats.update(artifacts=1, stored_bytes=len(raw))
            value = self._artifacts[uri]
            result = {
                "artifact_id": uri,
                "bytes": len(raw),
                "keys": [k[:80] for k in list(value)[:8]] if isinstance(value, dict) else [],
                "read": "read_artifact_slice with a key, key[index], or 1-20 line range",
            }
            attrs["tracegate.artifact_id"] = uri
            attrs["guard.saved_tokens_est"] = max(0, len(raw) - len(encode(result).encode())) // 4
        if self._collect("outputs"):
            attrs["gen_ai.tool.call.result"] = encode(redact(to_jsonable_python(result)))
        return result

    def _slice(self, artifact_id, key_or_line_range):
        """Read a key, key[index], or at most 20 one-based lines from this session."""
        if artifact_id not in self._artifacts:
            raise GuardError("Unknown conversation artifact.")
        data = self._artifacts[artifact_id]
        key = key_or_line_range
        if isinstance(data, dict) and key in data:
            part = data[key]
        elif match := re.fullmatch(r"([^\[\]]*)\[(\d{1,8})\]", key):
            name, index = match.groups()
            rows = data.get(name) if isinstance(data, dict) else data if not name else None
            if not isinstance(rows, list) or int(index) >= len(rows):
                raise GuardError("Unknown array index.")
            part = rows[int(index)]
        elif match := re.fullmatch(r"(\d{1,8})-(\d{1,8})", key):
            first, last = map(int, match.groups())
            text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)
            lines = text.splitlines()
            if not 1 <= first <= last <= len(lines) or last - first >= 20:
                raise GuardError("Use 1–20 existing lines.")
            part = "\n".join(lines[first - 1 : last])
        else:
            raise GuardError("Use an existing key, array index, or inclusive line range.")
        if len(encode(part).encode()) > 4096:
            raise GuardError("Narrow the requested slice.")
        return {"artifact_id": artifact_id, "data": part}

    def _intercept(self, exc, attrs, name, emit, previous_bytes):
        if isinstance(exc, WriteRetryBlocked):
            category = "unsafe_write_retry"
        elif isinstance(exc, DuplicateCall):
            category = "duplicate_loop"
        elif isinstance(exc, InvalidArguments):
            category = "schema_validation"
        elif isinstance(exc, MCPToolError):
            category = "mcp_tool_error"
            # SDK 3.x only accepts ok/error as status. Retain the RPC detail separately.
            attrs.update({"guard.mcp_is_error": True, "guard.mcp_status": "internal_error"})
        else:
            return
        # Conservative proxy for avoiding a repeated payload, not measured billing.
        attrs.update(
            {
                "guard.blocked": True,
                "guard.category": category,
                "guard.saved_tokens_est": previous_bytes // 4 if isinstance(exc, DuplicateCall) else 0,
            }
        )
        if not sentry_sdk.is_initialized():
            return
        if not self._active and (host := sentry_sdk.get_current_span()) is not None:
            host.status = "error"
            host.set_attributes(redact(attrs))
        if emit:
            tool = redact(name)
            with sentry_sdk.new_scope() as scope:
                scope.add_event_processor(_issue_without_locals)
                sentry_sdk.capture_message(
                    f"TraceGate blocked {category} in {tool}",
                    level="warning",
                    fingerprint=["tracegate", category, tool],
                    tags={"guard.category": category, "gen_ai.tool.name": tool},
                )

    def wrap(
        self,
        fn,
        *,
        schema=None,
        read_only=False,
        compact_over_bytes=1200,
        name=None,
        emit_sentry_issue: bool | None = None,
    ):
        """Return a callable with the same sync/async contract as fn. Writes are once per tool."""
        name = name or fn.__name__
        emit = self.emit_sentry_issue if emit_sentry_issue is None else emit_sentry_issue
        if type(emit) is not bool:
            raise TypeError("emit_sentry_issue must be a boolean")
        if type(read_only) is not bool:
            raise TypeError("read_only must be a boolean")
        if name in self.tools or compact_over_bytes < 1:
            raise ValueError("Tool name must be unique and compaction limit positive")
        signature = inspect.signature(fn, eval_str=schema is None)
        if schema is None:
            fields = {}
            for p in signature.parameters.values():
                if p.annotation is inspect.Parameter.empty or p.kind not in (
                    p.POSITIONAL_OR_KEYWORD,
                    p.KEYWORD_ONLY,
                ):
                    raise TypeError("Use annotated keyword parameters or provide a schema.")
                fields[p.name] = (p.annotation, ... if p.default is p.empty else p.default)
            schema = create_model("Arguments", __config__=ConfigDict(extra="forbid"), **fields)
        definition, validate = _contract(schema)

        @contextmanager
        def invocation(args, kwargs):
            with self._lock:
                self._stats["tool_calls"] += 1
            with self._span("execute_tool", name, **{"gen_ai.tool.name": name}) as attrs:
                previous_bytes = 0
                if _tool_id.get():
                    attrs["gen_ai.tool.call.id"] = _tool_id.get()
                try:
                    try:
                        raw = dict(kwargs)
                        if args:
                            raw = dict(signature.bind_partial(*args).arguments)
                            if raw.keys() & kwargs.keys():
                                raise InvalidArguments("Supply each argument once.")
                            raw.update(kwargs)
                        invalid = None
                        try:
                            checked = validate(raw)
                            signature.bind(**checked)
                        except InvalidArguments as exc:
                            checked, invalid = raw, exc
                        except TypeError:
                            checked, invalid = raw, InvalidArguments("Check required function parameters.")
                        digest = hashlib.sha256(encode(to_jsonable_python(checked)).encode()).hexdigest()
                    except (TypeError, ValueError) as exc:
                        if isinstance(exc, GuardError):
                            raise
                        raise InvalidArguments(
                            "Use named JSON arguments matching the tool schema."
                        ) from None
                    if self._collect("inputs"):
                        attrs["gen_ai.tool.call.arguments"] = encode(redact(to_jsonable_python(raw)))
                    with self._lock:
                        key = (name, digest)
                        previous_bytes = self._returned_bytes.get(key, 0)
                        self._seen[key] += 1
                        attrs.update({"tracegate.attempt": self._seen[key], "tracegate.args_hash": digest})
                        if name in self._writes:
                            raise WriteRetryBlocked("A write was already attempted. Verify its outcome.")
                        if self._seen[key] > 1:
                            raise DuplicateCall("Duplicate arguments blocked. Reuse the earlier result.")
                        if invalid:
                            raise invalid
                        if not read_only:
                            self._writes.add(name)
                    yield checked, attrs
                    with self._lock:
                        if read_only and "tracegate.artifact_id" not in attrs:
                            self._returned_bytes[key] = attrs["tracegate.raw_bytes"]
                except BaseException as exc:
                    with self._lock:
                        self._stats["rejected" if isinstance(exc, GuardError) else "errors"] += 1
                    self._intercept(exc, attrs, name, emit, previous_bytes)
                    raise

        @wraps(fn)
        def sync(*args, **kwargs):
            with invocation(args, kwargs) as (params, attrs):
                return self._compact(fn(**params), compact_over_bytes, attrs)

        @wraps(fn)
        async def asynchronous(*args, **kwargs):
            with invocation(args, kwargs) as (params, attrs):
                return self._compact(await fn(**params), compact_over_bytes, attrs)

        wrapped = (
            asynchronous
            if inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(fn.__call__)
            else sync
        )
        self.tools[name] = wrapped
        self._issues[name] = emit
        self.definitions.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": inspect.getdoc(fn) or name,
                    "parameters": definition,
                },
            }
        )
        return wrapped

    def openai(self, call):
        """Dispatch a Chat Completions tool call (SDK object or dict). Await async tools."""
        name = "unregistered"
        try:
            function = _get(call, "function")
            tool = self.tools[_get(function, "name")]
            name = _get(function, "name")
            args = json.loads(_get(function, "arguments"))
            if not isinstance(args, dict):
                raise TypeError
        except (ValueError, KeyError, TypeError, AttributeError):
            with self._span("execute_tool", name, **{"gen_ai.tool.name": name}) as attrs:
                exc = InvalidArguments("Use a registered function with JSON object arguments.")
                with self._lock:
                    self._stats.update(tool_calls=1, rejected=1)
                self._intercept(exc, attrs, name, self._issues.get(name, self.emit_sentry_issue), 0)
                raise exc from None
        call_id = call.get("id") if isinstance(call, dict) else getattr(call, "id", None)

        async def dispatch():
            token = _tool_id.set(call_id)
            try:
                return await tool(**args)
            finally:
                _tool_id.reset(token)

        if inspect.iscoroutinefunction(tool):
            return dispatch()
        token = _tool_id.set(call_id)
        try:
            return tool(**args)
        finally:
            _tool_id.reset(token)

    def mcp(self, client, tool, **options):
        """Register an MCP listing entry. The host owns client initialization and shutdown."""
        name = _get(tool, "name")
        parameters = inspect.signature(client.call_tool).parameters
        meta_param = parameters.get("meta")
        accepts_meta = meta_param is not None and meta_param.kind in (
            inspect.Parameter.KEYWORD_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
        requires_meta = accepts_meta and meta_param.default is inspect.Parameter.empty
        accepts_meta = accepts_meta or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()
        )

        async def call(**args):
            # The Python MCP client maps its meta keyword to params._meta.
            meta = propagation_headers() if accepts_meta else {}
            kwargs = {"meta": meta} if meta or requires_meta else {}
            result = await client.call_tool(name, arguments=args, **kwargs)
            _check_mcp_error(result)
            return to_jsonable_python(result, fallback=_result_fallback)

        return self.wrap(call, schema=_get(tool, "inputSchema"), name=name, **options)


@contextmanager
def session(conversation_id: str, agent_name="agent", **options):
    """Nest inside a host trace. Never initialize, flush, or replace a host SDK client."""
    g = Session(conversation_id, agent_name, **options)
    with sentry_sdk.isolation_scope():
        if sentry_sdk.is_initialized():
            sentry_sdk.ai.set_conversation_id(conversation_id)
        g._active = True
        with g._span("invoke_agent", agent_name) as attrs:
            token = _session.set(g)
            try:
                yield g
            finally:
                _session.reset(token)
                attrs.update({"tracegate." + k: v for k, v in g.summary().items()})
                g._closed = True
                g._artifacts.clear()
