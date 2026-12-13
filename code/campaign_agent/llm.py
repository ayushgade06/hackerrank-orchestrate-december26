"""LLM access for every role (parser, vision, planner, judge).

Provider-neutral on top, one adapter underneath. Only AnthropicAdapter imports a provider SDK; switching to
Gemini or Pair means one new adapter class with the same call() signature.

Neutral message format (what callers build and what the cache stores):
  {"role": "user"|"assistant", "content": [block, ...]}
  blocks: {"type": "text", "text"}
          {"type": "image", "media_type", "data"}                     # base64
          {"type": "tool_use", "id", "name", "input"}
          {"type": "tool_result", "tool_use_id", "content": str, "is_error": bool}
          {"type": "opaque", "provider", "data"}                      # e.g. thinking blocks, replayed unchanged
Tools are ToolSpec(name, description, input_model): a pydantic model, so tools.py validates with the same type.

Determinism comes from the on-disk response cache and from code making the decisions, not from sampling
parameters (D33: temperature is not sent; this API rejects it on these models).
"""
import hashlib
import json
import os
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
Role = Literal["parser", "vision", "planner", "judge"]
ROLES: tuple[Role, ...] = ("parser", "vision", "planner", "judge")

# Defaults when the .env leaves a value out. Models are always read from .env (D34).
DEFAULT_EFFORT: dict[Role, str] = {"parser": "low", "vision": "low", "planner": "medium", "judge": "medium"}
DEFAULT_MAX_TOKENS: dict[Role, int] = {"parser": 8000, "vision": 4000, "planner": 16000, "judge": 8000}

# ESTIMATES in USD per million tokens, checked against platform.claude.com/docs/en/about-claude/pricing on
# 2026-12-12. cache_write is the 5-minute write (1.25x input). Haiku 5.5 bills prompts over 100K tokens
# (input + cache reads + cache writes) at the long rates for the whole request.
PRICES_USD_PER_MTOK_ESTIMATE: dict[str, dict[str, float]] = {
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_write": 2.50, "cache_read": 0.10},
}
LONG_PROMPT_PRICES_ESTIMATE: dict[str, tuple[int, dict[str, float]]] = {
    "claude-haiku-5-5": (100_000, {"input": 0.50, "output": 2.50, "cache_write": 0.625, "cache_read": 0.05}),
}


# ---------------------------------------------------------------- errors (callers never see SDK types)
class LLMError(Exception):
    """Base class. Carries the provider's message; never the key."""


class LLMAuthError(LLMError): ...
class LLMNotFound(LLMError): ...          # e.g. an unknown model id
class LLMBadRequest(LLMError): ...
class LLMRateLimited(LLMError): ...       # still 429 after the SDK's retries (which honour retry-after)
class LLMUnavailable(LLMError): ...       # 5xx / overloaded / connection / timeout after retries
class LLMRefusal(LLMError): ...           # stop_reason == "refusal"
class LLMOutputError(LLMError):           # structured output still invalid after one repair attempt
    def __init__(self, msg: str, raw_text: str):
        super().__init__(msg)
        self.raw_text = raw_text


# ---------------------------------------------------------------- neutral types
@dataclass(frozen=True)
class RoleConfig:
    model: str
    effort: str
    max_tokens: int


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    strict: bool = False   # constrained decoding; the API caps total grammar size, so keep it for big schemas (D36)


@dataclass
class Usage:
    input_tokens: int = 0          # uncached input only
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class Response:
    content: list[dict]
    stop_reason: str               # end_turn | tool_use | max_tokens | refusal | ...
    usage: Usage
    model: str
    cache_hit: bool = False

    @property
    def text(self) -> str:
        return "".join(b["text"] for b in self.content if b["type"] == "text")

    @property
    def tool_calls(self) -> list[dict]:
        return [b for b in self.content if b["type"] == "tool_use"]


@dataclass
class Completion:
    response: Response
    parsed: BaseModel | None = None
    attempts: int = 1
    responses: list[Response] = field(default_factory=list)


def load_config() -> dict[Role, RoleConfig]:
    load_dotenv(REPO_ROOT / "code" / ".env")
    out = {}
    for r in ROLES:
        model = os.environ.get(f"{r.upper()}_MODEL")
        if not model:
            raise LLMError(f"{r.upper()}_MODEL is not set (code/.env)")
        out[r] = RoleConfig(model=model, effort=os.environ.get(f"{r.upper()}_EFFORT", DEFAULT_EFFORT[r]),
                            max_tokens=int(os.environ.get(f"{r.upper()}_MAX_TOKENS", DEFAULT_MAX_TOKENS[r])))
    return out


def estimate_cost(model: str, u: Usage) -> float | None:
    p = PRICES_USD_PER_MTOK_ESTIMATE.get(model)
    if p is None:
        return None
    long = LONG_PROMPT_PRICES_ESTIMATE.get(model)
    if long and u.input_tokens + u.cache_read_tokens + u.cache_write_tokens > long[0]:
        p = long[1]
    return (u.input_tokens * p["input"] + u.output_tokens * p["output"]
            + u.cache_write_tokens * p["cache_write"] + u.cache_read_tokens * p["cache_read"]) / 1e6


# ---------------------------------------------------------------- adapter
class Adapter(Protocol):
    provider: str

    def call(self, *, model: str, system: str, messages: list[dict], tools: list[ToolSpec], effort: str,
             output_model: type[BaseModel] | None, max_tokens: int, cache_tail: bool) -> Response: ...


class AnthropicAdapter:
    """The only place the anthropic SDK is imported."""
    provider = "anthropic"

    def __init__(self, max_retries: int, timeout_s: float):
        import anthropic
        self._sdk = anthropic
        # The SDK retries 408/409/429/5xx/connection errors with backoff and honours retry-after(-ms).
        self._client = anthropic.Anthropic(max_retries=max_retries, timeout=timeout_s)

    def _block_out(self, b: dict) -> dict:
        t = b["type"]
        if t == "image":
            return {"type": "image", "source": {"type": "base64", "media_type": b["media_type"], "data": b["data"]}}
        if t == "tool_result":
            return {"type": "tool_result", "tool_use_id": b["tool_use_id"], "content": b["content"],
                    "is_error": b.get("is_error", False)}
        if t == "opaque":
            return b["data"]
        return b                                   # text, tool_use: same shape

    def _block_in(self, b) -> dict:
        if b.type == "text":
            return {"type": "text", "text": b.text}
        if b.type == "tool_use":
            return {"type": "tool_use", "id": b.id, "name": b.name, "input": b.input}
        # thinking (and anything new): keep the exact block so it can be passed back unchanged
        return {"type": "opaque", "provider": self.provider, "data": b.model_dump(mode="json", exclude_none=True)}

    def call(self, *, model, system, messages, tools, effort, output_model, max_tokens, cache_tail) -> Response:
        sdk = self._sdk
        output_config: dict[str, Any] = {"effort": effort}
        if output_model is not None:
            output_config["format"] = {"type": "json_schema", "schema": sdk.transform_schema(output_model)}
        kwargs: dict[str, Any] = dict(
            model=model, max_tokens=max_tokens, output_config=output_config,
            # Breakpoint on the system prompt caches tools + system (render order tools -> system -> messages).
            # Everything case-specific lives in messages, after it.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": m["role"], "content": [self._block_out(b) for b in m["content"]]} for m in messages],
        )
        if tools:
            kwargs["tools"] = [{"name": t.name, "description": t.description, "strict": t.strict,
                                "input_schema": sdk.transform_schema(t.input_model)} for t in tools]
        if cache_tail:
            kwargs["cache_control"] = {"type": "ephemeral"}   # tool loop: each turn reads the previous turn's prefix
        try:
            r = self._client.messages.create(**kwargs)
        except sdk.AuthenticationError as e:
            raise LLMAuthError(f"401 {e.message}") from None
        except sdk.PermissionDeniedError as e:
            raise LLMAuthError(f"403 {e.message}") from None
        except sdk.NotFoundError as e:
            raise LLMNotFound(f"404 {e.message}") from None
        except sdk.RateLimitError as e:
            raise LLMRateLimited(f"429 {e.message}") from None
        except sdk.BadRequestError as e:
            raise LLMBadRequest(f"400 {e.message}") from None
        except sdk.APIStatusError as e:
            if e.status_code >= 500:
                raise LLMUnavailable(f"{e.status_code} {e.message}") from None
            raise LLMBadRequest(f"{e.status_code} {e.message}") from None
        except (sdk.APIConnectionError, sdk.APITimeoutError) as e:
            raise LLMUnavailable(f"connection: {e}") from None
        u = r.usage
        return Response(content=[self._block_in(b) for b in r.content], stop_reason=r.stop_reason or "",
                        model=r.model, usage=Usage(input_tokens=u.input_tokens, output_tokens=u.output_tokens,
                                                   cache_read_tokens=u.cache_read_input_tokens or 0,
                                                   cache_write_tokens=u.cache_creation_input_tokens or 0))


ADAPTERS = {"anthropic": AnthropicAdapter}


# ---------------------------------------------------------------- rate limit
class RpmLimiter:
    """At most `rpm` real API calls in any 60 s window (cache hits do not count)."""

    def __init__(self, rpm: int):
        self.rpm, self._times, self._lock = rpm, deque(), threading.Lock()

    def wait(self) -> None:
        if self.rpm <= 0:
            return
        with self._lock:
            while True:
                now = time.monotonic()
                while self._times and now - self._times[0] >= 60:
                    self._times.popleft()
                if len(self._times) < self.rpm:
                    self._times.append(now)
                    return
                time.sleep(60 - (now - self._times[0]) + 0.01)


# ---------------------------------------------------------------- client
class LLM:
    def __init__(self, *, adapter: Adapter | None = None, config: dict[Role, RoleConfig] | None = None,
                 cache_dir: Path | None = None, usage_path: Path | None = None, run_id: str | None = None):
        load_dotenv(REPO_ROOT / "code" / ".env")
        self.config = config or load_config()
        provider = os.environ.get("LLM_PROVIDER", "anthropic")
        self.adapter = adapter or ADAPTERS[provider](max_retries=int(os.environ.get("LLM_MAX_RETRIES", "4")),
                                                     timeout_s=float(os.environ.get("LLM_TIMEOUT_S", "300")))
        self.limiter = RpmLimiter(int(os.environ.get("LLM_RPM", "50")))
        self.cache_dir = cache_dir or Path(os.environ.get("LLM_CACHE_DIR") or REPO_ROOT / "code" / ".cache" / "llm")
        self.run_id = run_id or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
        self.usage_path = usage_path or REPO_ROOT / "code" / "runs" / f"usage-{self.run_id}.jsonl"
        self._lock = threading.Lock()

    # ------------------------------------------------ cache
    def _key(self, cfg: RoleConfig, system, messages, tools, output_model) -> str:
        payload = {"model": cfg.model, "system": system, "messages": messages, "effort": cfg.effort,
                   "max_tokens": cfg.max_tokens,
                   "tools": [{"name": t.name, "description": t.description, "strict": t.strict,
                              "schema": t.input_model.model_json_schema()} for t in tools],
                   "output_schema": output_model.model_json_schema() if output_model else None}
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def _cache_path(self, key: str) -> Path:
        return self.cache_dir / key[:2] / f"{key}.json"

    # ------------------------------------------------ ledger
    def _record(self, role: Role, case_id: str | None, r: Response, latency_s: float, attempt: int) -> None:
        u = r.usage
        row = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), "run_id": self.run_id,
               "case_id": case_id, "role": role, "provider": self.adapter.provider, "model": r.model,
               **asdict(u), "cache_hit": r.cache_hit, "latency_s": round(latency_s, 3),
               "cost_usd_est": 0.0 if r.cache_hit else estimate_cost(r.model, u),
               "stop_reason": r.stop_reason, "attempt": attempt}
        with self._lock:
            self.usage_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.usage_path, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(row) + "\n")

    def _call(self, role: Role, system: str, messages: list[dict], tools: list[ToolSpec],
              output_model: type[BaseModel] | None, case_id: str | None, cache_tail: bool, attempt: int) -> Response:
        cfg = self.config[role]
        key = self._key(cfg, system, messages, tools, output_model)
        path = self._cache_path(key)
        t0 = time.monotonic()
        if path.exists():
            d = json.loads(path.read_text(encoding="utf-8"))
            r = Response(content=d["content"], stop_reason=d["stop_reason"], model=d["model"],
                         usage=Usage(**d["usage"]), cache_hit=True)
        else:
            self.limiter.wait()
            r = self.adapter.call(model=cfg.model, system=system, messages=messages, tools=tools,
                                  effort=cfg.effort, output_model=output_model, max_tokens=cfg.max_tokens,
                                  cache_tail=cache_tail)
            if r.stop_reason not in ("refusal", "max_tokens"):   # never cache a truncated or refused answer
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"content": r.content, "stop_reason": r.stop_reason, "model": r.model,
                                           "usage": asdict(r.usage)}, ensure_ascii=False), encoding="utf-8")
                tmp.replace(path)
        self._record(role, case_id, r, time.monotonic() - t0, attempt)
        if r.stop_reason == "refusal":
            raise LLMRefusal(f"{role} call refused by {r.model}")
        return r

    # ------------------------------------------------ public interface
    def complete(self, role: Role, system: str, user: str | list[dict], *,
                 output_model: type[BaseModel] | None = None, case_id: str | None = None) -> Completion:
        """One request, one answer. With output_model: structured output, validated against the pydantic model;
        on failure one repair turn carrying the validation error, then LLMOutputError."""
        content = [{"type": "text", "text": user}] if isinstance(user, str) else user
        messages = [{"role": "user", "content": content}]
        r = self._call(role, system, messages, [], output_model, case_id, False, 1)
        if output_model is None:
            return Completion(response=r, responses=[r])
        responses = [r]
        for attempt in (1, 2):
            try:
                return Completion(response=r, parsed=output_model.model_validate_json(r.text),
                                  attempts=attempt, responses=responses)
            except ValidationError as e:
                err = str(e)
            if attempt == 2:
                raise LLMOutputError(f"{role}: output failed {output_model.__name__} validation twice: {err}",
                                     r.text)
            messages = messages + [
                {"role": "assistant", "content": [b for b in r.content if b["type"] != "tool_use"]},
                {"role": "user", "content": [{"type": "text", "text":
                    f"Your JSON failed validation against {output_model.__name__}:\n{err}\n"
                    "Return the corrected JSON only."}]}]
            r = self._call(role, system, messages, [], output_model, case_id, False, 2)
            responses.append(r)
        raise AssertionError("unreachable")

    def turn(self, role: Role, system: str, messages: list[dict], tools: list[ToolSpec], *,
             case_id: str | None = None) -> Response:
        """One tool-loop turn. The caller appends response.content as the assistant message (opaque blocks
        included, unchanged), runs the tool calls and appends the tool_result blocks in one user message."""
        return self._call(role, system, messages, tools, None, case_id, True, 1)
