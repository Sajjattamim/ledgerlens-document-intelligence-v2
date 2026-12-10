"""Stateless structured text over the one approved Azure GPT-4.1 Responses endpoint."""

import json
import math
import os
import re
import stat
from pathlib import Path

import httpx

from . import azure_schema

_AZURE_ENDPOINT = re.compile(
    r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.services\.ai\.azure\.com/openai/v1/responses\Z"
)
MODEL = "gpt-4.1"
_PRIVATE_DIR = Path("/srv/ledgerlens/private")
_RESPONSE_LIMIT = 64 * 1024


class AzureResponsesError(RuntimeError):
    """Public diagnostic: a fixed status only, never request/response objects or file paths."""

    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


def _configured_binding() -> tuple[str, Path]:
    # Both settings belong to the operator. Check the exact pin before opening a credential and retain
    # this single verified destination for the entire request, independently of any later env changes.
    if os.getenv("LEDGERLENS_LLM_ENABLED", "").lower() not in ("1", "true"):
        raise AzureResponsesError("disabled")
    endpoint = os.getenv("LEDGERLENS_AZURE_ALLOWED_ENDPOINT", "")
    if (
        os.getenv("LEDGERLENS_LLM_PROVIDER") != "azure-responses"
        or not _AZURE_ENDPOINT.fullmatch(endpoint)
        or os.getenv("LEDGERLENS_LLM_BASE_URL") != endpoint
        or os.getenv("LEDGERLENS_LLM_MODEL") != MODEL
        or os.getenv("LEDGERLENS_LLM_STRATEGY") != "evidence_ids"
    ):
        raise AzureResponsesError("configuration_error")
    path = Path(os.getenv("LEDGERLENS_AZURE_KEY_FILE", ""))
    if path.parent != _PRIVATE_DIR or not path.name or path.name == "..":
        raise AzureResponsesError("configuration_error")
    return endpoint, path


def configured_key_path() -> Path:
    return _configured_binding()[1]


def _read_key(path: Path) -> str:
    # Pin directories by fd so even a concurrent symlink swap cannot redirect the credential read.
    flags = os.O_RDONLY | os.O_NOFOLLOW
    parent = os.open(path.anchor, flags | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(path.name, flags | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or stat.S_IMODE(meta.st_mode) != 0o600:
            raise AzureResponsesError("configuration_error")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(4099)  # 4096 plus optional CRLF, plus one byte to detect overflow.
    finally:
        os.close(fd)
    key = raw[:-2] if raw.endswith(b"\r\n") else raw.removesuffix(b"\n")
    if not re.fullmatch(rb"[!-~]{1,4096}", key):
        raise AzureResponsesError("configuration_error")
    return key.decode("ascii")


def _credential(path):
    try:
        return _read_key(path)
    except (OSError, ValueError):
        pass
    # Raise outside the handler: even __context__ must not retain an OS error with the path.
    raise AzureResponsesError("configuration_error")


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _invalid_constant(_):
    raise ValueError


def _finite(raw):
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError
    return value


def _json(data):
    return json.loads(data, object_pairs_hook=_object, parse_constant=_invalid_constant, parse_float=_finite)


def _read_json(response, limit):
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError
    body = bytearray()
    for chunk in response.iter_bytes():
        if len(body) + len(chunk) > limit:
            raise ValueError
        body.extend(chunk)
    return _json(body.decode("utf-8"))


def _http_status(res):
    status = res.status_code
    if status not in (400, 404, 422, 429):
        return {
            401: "authentication_error",
            402: "quota_exceeded",
            403: "permission_denied",
            408: "timeout",
            504: "timeout",
        }.get(status, "unavailable")
    # Never expose the upstream code, message, headers or body. Recognize a few known codes only.
    try:
        code = _read_json(res, 4096)["error"]["code"]
    except (ValueError, TypeError, KeyError, RecursionError):
        code = None
    if code in ("insufficient_quota", "QuotaExceeded", "quota_exceeded"):
        return "quota_exceeded"
    if code in ("content_filter", "content_policy_violation"):
        return "refused"
    if code in ("DeploymentNotFound", "ModelNotFound", "OperationNotSupported", "model_not_found"):
        return "unsupported_model"
    return {404: "endpoint_not_found", 429: "rate_limited"}.get(status, "request_rejected")


def _parse(reply, schema):
    if (
        reply.get("object", "response") != "response"
        or reply.get("store", False) is not False
        or reply.get("tools")
        or reply.get("previous_response_id")
    ):
        raise ValueError
    status = reply.get("status")
    if status == "failed" or reply.get("error") is not None:
        raise AzureResponsesError("unavailable")
    if status in ("incomplete", "in_progress", "queued", "cancelled"):
        details = reply.get("incomplete_details") or {}
        raise AzureResponsesError(
            "refused" if details.get("reason") == "content_filter" else "incomplete_response"
        )
    if status != "completed" or reply.get("incomplete_details") is not None:
        raise ValueError
    model = reply["model"]
    if not isinstance(model, str) or not re.fullmatch(r"gpt-4\.1(?:-[0-9]{4}-[0-9]{2}-[0-9]{2})?", model):
        raise AzureResponsesError("unsupported_model")
    (item,) = reply["output"]
    if item.get("type") != "message" or item.get("role") != "assistant":
        raise ValueError
    if item.get("status") != "completed":
        raise AzureResponsesError("incomplete_response")
    (part,) = item["content"]
    if part.get("type") == "refusal":
        raise AzureResponsesError("refused")
    if part.get("type") != "output_text" or not isinstance(part.get("text"), str) or part.get("annotations"):
        raise ValueError
    obj = _json(part["text"])
    if not isinstance(obj, dict) or not azure_schema.matches(schema, obj):
        raise ValueError
    return obj, model


def _validate_request(instructions, input_text, name, schema, max_output_tokens):
    try:
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
            or type(max_output_tokens) is not int
            or not 16 <= max_output_tokens <= 2048
            or any(
                type(t) is not str or not t.strip() or len(t) > limit or len(t.encode()) > limit
                for t, limit in ((instructions, 8192), (input_text, 32768))
            )
            or len(json.dumps(schema, allow_nan=False, ensure_ascii=True)) > 16384
        ):
            raise ValueError
        azure_schema.check_schema(schema)
        return
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
        pass
    raise AzureResponsesError("invalid_request")


def respond_structured(
    *, instructions: str, input_text: str, name: str, schema: dict, max_output_tokens: int = 600
) -> tuple[dict, str]:
    """Send caller-approved text only. The caller owns minimization, output semantics and authorization."""
    endpoint, path = _configured_binding()
    _validate_request(instructions, input_text, name, schema, max_output_tokens)
    key = _credential(path)
    payload = {
        "model": MODEL,
        "store": False,
        "stream": False,
        "max_output_tokens": max_output_tokens,
        "instructions": instructions,
        "input": input_text,
        "text": {"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
    }
    try:
        with (
            httpx.Client(
                timeout=httpx.Timeout(24, connect=4), follow_redirects=False, trust_env=False
            ) as client,
            client.stream(
                "POST", endpoint, json=payload, headers={"api-key": key, "Accept-Encoding": "identity"}
            ) as res,
        ):
            if res.status_code != 200:
                raise AzureResponsesError(_http_status(res))
            reply = _read_json(res, _RESPONSE_LIMIT)
        return _parse(reply, schema)
    except httpx.TimeoutException:
        status = "timeout"
    except (httpx.HTTPError, OSError):
        status = "unavailable"
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        status = "invalid_response"
    # httpx exceptions carry a request (including credentials); JSONDecodeError carries its input document.
    raise AzureResponsesError(status)
