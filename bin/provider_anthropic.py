"""Provider for the Anthropic Messages API (completion interface; docs/design/llm-providers.md).

Structured output goes as output_config.format (a JSON schema), the answer coming back as text
(docs/design/provider-batch.md step 0a; a forced tool choice is refused by the newer models). The API accepts only part
of JSON Schema, so the schema sent is made acceptable (acceptable); one that can't be, or a format the API refuses with
a 400, goes in the prompt instead. Either way completion.py validates the reply against the full schema.
max_tokens must always be given (this provider requires it); stop_reason=max_tokens counts as truncated, no retry.
"""
from __future__ import annotations

import copy

from provider_http import RATE_LIMITED, call, never_sent, retry_after, schema_in_prompt
from runtime_ports import CompletionResult

DEFAULT_BASE = "https://api.anthropic.com"
VERSION = "2023-06-01"


def _headers(conf: dict) -> dict:
    return {"x-api-key": conf.get("_key") or "", "anthropic-version": VERSION}


# Keywords the API's structured output doesn't take; they are dropped from what is sent (completion.py still checks the
# reply against the full schema, so they are still enforced).
DROPPED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength", "maxLength",
           "pattern", "minItems", "maxItems", "uniqueItems", "contains", "minContains", "maxContains", "prefixItems",
           "minProperties", "maxProperties"}
# Keywords holding one schema / a list of schemas / a mapping of names to schemas: walked as schema positions, so a
# property that happens to be called "pattern" is a property, not a keyword.
ONE, MANY, NAMED = ("items", "not"), ("anyOf", "allOf"), ("properties",)


class _NotAcceptable(Exception):
    pass


def _fix(s):
    if not isinstance(s, dict):
        return s
    if "$ref" in s or "oneOf" in s:   # recursion can't be told apart cheaply; oneOf isn't in the supported list
        raise _NotAcceptable
    out = {k: v for k, v in s.items() if k not in DROPPED}
    t = s.get("type")
    if t == "object" or (isinstance(t, list) and "object" in t) or "properties" in s:
        if not s.get("properties"):
            raise _NotAcceptable   # closing it would force {}, which the original accepts: a silently wrong answer
        if s.get("additionalProperties", False) is not False:
            raise _NotAcceptable
        if not set(s.get("required") or ()) <= set(s["properties"]):
            raise _NotAcceptable   # closed, a required key it doesn't list could never be given
        out["additionalProperties"] = False
    if any(isinstance(x, dict) and (x.get("type") == "object" or "properties" in x) for x in s.get("allOf") or ()):
        raise _NotAcceptable   # objects closed one by one admit together only what each lists: maybe nothing
    for k in ONE:
        if isinstance(s.get(k), dict):
            out[k] = _fix(s[k])
    for k in MANY:
        if isinstance(s.get(k), list):
            out[k] = [_fix(x) for x in s[k]]
    for k in NAMED:
        if isinstance(s.get(k), dict):
            out[k] = {name: _fix(x) for name, x in s[k].items()}
    return out


def acceptable(schema: dict) -> dict | None:
    """The schema as the API's structured output takes it, or None when it can't be made so (then the prompt form)."""
    try:
        return _fix(copy.deepcopy(schema))
    except _NotAcceptable:
        return None


def _format_refused(status, err: str) -> bool:
    return status == 400 and any(w in err for w in ("output_config", "json_schema", "schema"))


def complete(req, conf) -> CompletionResult:
    url = (conf.get("base_url") or DEFAULT_BASE).rstrip("/") + "/v1/messages"
    fmt = acceptable(req.schema) if req.schema is not None else None

    def body(as_format: bool) -> dict:
        prompt = req.prompt if req.schema is None or as_format else schema_in_prompt(req.prompt, req.schema)
        b = {"model": req.model, "max_tokens": req.max_tokens, "messages": [{"role": "user", "content": prompt}]}
        if req.system:
            b["system"] = req.system
        if as_format:
            b["output_config"] = {"format": {"type": "json_schema", "schema": fmt}}
        return b

    status, data, headers, err = call("POST", url, body(fmt is not None), _headers(conf), req.timeout_s)
    if fmt is not None and _format_refused(status, err):   # the format refused: the prompt form, in this call only
        status, data, headers, err = call("POST", url, body(False), _headers(conf), req.timeout_s)
    if status in RATE_LIMITED:
        return CompletionResult(False, stop="rate_limited", error=err, retry_after_s=retry_after(headers))
    if status != 200 or not isinstance(data, dict):
        return CompletionResult(False, stop="error", error=err or f"HTTP {status}", started=not never_sent(status, err))
    usage = data.get("usage") or {}
    reason = data.get("stop_reason")
    stop = {"max_tokens": "length", "refusal": "refused"}.get(reason, "end")
    text = "".join(b.get("text", "") for b in data.get("content") or [] if b.get("type") == "text")
    read, wrote = usage.get("cache_read_input_tokens") or 0, usage.get("cache_creation_input_tokens") or 0
    tokens_in = None if usage.get("input_tokens") is None else usage["input_tokens"] + read + wrote   # the API's is the uncached rest
    return CompletionResult(stop == "end", text=text, stop=stop, error="" if stop == "end" else f"stop_reason={reason}",
                            input_tokens=tokens_in, output_tokens=usage.get("output_tokens"),
                            cache_read_tokens=read if tokens_in is not None else None,
                            cache_write_tokens=wrote if tokens_in is not None else None,
                            models=(data["model"],) if isinstance(data.get("model"), str) and data["model"] else ())


def health(conf) -> tuple:
    status, _, _, err = call("GET", (conf.get("base_url") or DEFAULT_BASE).rstrip("/") + "/v1/models", None, _headers(conf), 20)
    return (status == 200), ("" if status == 200 else err or f"HTTP {status}")


def list_models(conf) -> list[str]:
    """The models this key can see (newest first; agenthub llm setup lets the user choose, the platform doesn't guess
    model names). Can't get them → empty."""
    status, data, _, _ = call("GET", (conf.get("base_url") or DEFAULT_BASE).rstrip("/") + "/v1/models?limit=100", None,
                              _headers(conf), 20)
    return [m.get("id") for m in (data or {}).get("data") or [] if m.get("id")] if status == 200 else []
