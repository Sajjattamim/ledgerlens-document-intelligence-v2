"""Only synthetic credentials and in-process HTTP responses; never contact Azure."""

import json
import os

import httpx
import pytest
from ledgerlens import azure_responses as module

URL = "https://fixture-resource.services.ai.azure.com/openai/v1/responses"
SNAPSHOT = "gpt-4.1-2025-04-14"
SCHEMA = {
    "type": "object",
    "properties": {"topic": {"type": "string", "enum": ["review", "search"]}},
    "required": ["topic"],
    "additionalProperties": False,
}
ARGS = {
    "instructions": "Classify a fictional request.",
    "input_text": "Review or search?",
    "name": "route_v1",
    "schema": SCHEMA,
}


def answer(text='{"topic":"review"}', **overrides):
    return {
        "object": "response",
        "status": "completed",
        "model": SNAPSHOT,
        "store": False,
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text}],
            }
        ],
        **overrides,
    }


@pytest.fixture(name="az")
def offline_azure(monkeypatch, tmp_path):
    # Do not open an installed credential, read an ambient key or allow test mistakes to touch the network.
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected HTTP request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unexpected)

    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    key = private / "test-key"
    key.write_bytes(b"unit-fixture-not-a-credential\n")
    key.chmod(0o600)
    monkeypatch.setattr(module, "_PRIVATE_DIR", private)
    for k, v in {
        "LLM_ENABLED": "1",
        "LLM_PROVIDER": "azure-responses",
        "LLM_MODEL": "gpt-4.1",
        "LLM_BASE_URL": URL,
        "AZURE_ALLOWED_ENDPOINT": URL,
        "LLM_STRATEGY": "evidence_ids",
        "AZURE_KEY_FILE": str(key),
    }.items():
        monkeypatch.setenv("LEDGERLENS_" + k, v)
    return module


def serve(monkeypatch, handler):
    calls = []

    def send(_transport, request):
        calls.append(request)
        return handler(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    return calls


def test_reusable_client_sends_a_single_stateless_responses_request(az, monkeypatch):
    def receive(req):
        assert req.method == "POST" and str(req.url) == URL
        assert (
            req.headers["api-key"] == "unit-fixture-not-a-credential" and "authorization" not in req.headers
        )
        assert req.headers["accept-encoding"] == "identity"
        body = json.loads(req.read())
        assert body == {
            "model": "gpt-4.1",
            "instructions": ARGS["instructions"],
            "input": ARGS["input_text"],
            "text": {"format": {"type": "json_schema", "name": "route_v1", "strict": True, "schema": SCHEMA}},
            "max_output_tokens": 600,
            "store": False,
            "stream": False,
        }
        return httpx.Response(200, json=answer())

    calls = serve(monkeypatch, receive)
    assert az.respond_structured(**ARGS) == ({"topic": "review"}, SNAPSHOT)
    assert len(calls) == 1


def fails(az, status, **kwargs):
    with pytest.raises(az.AzureResponsesError) as caught:
        az.respond_structured(**(ARGS | kwargs))
    assert caught.value.status == str(caught.value) == status
    assert caught.value.__cause__ is None


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        URL + "/",
        URL + "?api-version=2025-04-01",
        URL + "#",
        URL.replace("https:", "http:"),
        URL.replace("fixture-resource", "another-resource"),
        URL.replace(".com/", ".com:443/"),
        URL.replace(".com/", ".com.invalid/"),
        URL.replace("https://", "https://user@"),
        URL.replace("responses", "chat/completions"),
        URL.replace("v1/", "v1/%2e/"),
        URL.replace(".com/", ".com\\@other.invalid/"),
    ],
)
def test_bad_binding_fails_before_any_credential_access(az, monkeypatch, url):
    monkeypatch.setattr(az, "_read_key", lambda _: pytest.fail("key opened before binding was verified"))
    if url is None:
        monkeypatch.delenv("LEDGERLENS_LLM_BASE_URL")
    else:
        monkeypatch.setenv("LEDGERLENS_LLM_BASE_URL", url)
    fails(az, "configuration_error")


@pytest.mark.parametrize("binding", [None, "", "https://example.invalid/openai/v1/responses", URL + "/"])
def test_operator_pin_is_required_before_key_access(az, monkeypatch, binding):
    monkeypatch.setattr(az, "_read_key", lambda _: pytest.fail("unapproved destination reached a credential"))
    if binding is None:
        monkeypatch.delenv("LEDGERLENS_AZURE_ALLOWED_ENDPOINT")
    else:
        monkeypatch.setenv("LEDGERLENS_AZURE_ALLOWED_ENDPOINT", binding)
        monkeypatch.setenv("LEDGERLENS_LLM_BASE_URL", binding)
    fails(az, "configuration_error")


@pytest.mark.parametrize(
    "name,value,status",
    [
        ("LLM_ENABLED", "0", "disabled"),
        ("LLM_PROVIDER", "openai", "configuration_error"),
        ("LLM_STRATEGY", "spans", "configuration_error"),
        ("LLM_MODEL", "gpt-4.1-mini", "configuration_error"),
        ("AZURE_KEY_FILE", "relative-key", "configuration_error"),
    ],
)
def test_no_ambient_auth_or_implicit_model_defaults(az, monkeypatch, name, value, status):
    monkeypatch.setenv("LEDGERLENS_" + name, value)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-fictional-key")
    monkeypatch.setenv("LEDGERLENS_LLM_API_KEY", "unused-fictional-key")
    fails(az, status)


@pytest.mark.parametrize(
    "kind",
    [
        "absent",
        "group_read",
        "readonly",
        "oversize",
        "empty",
        "multiline",
        "nonascii",
        "symlink",
        "directory",
        "fifo",
        "outside",
        "parent_symlink",
    ],
)
def test_only_bounded_regular_private_0600_file(az, monkeypatch, tmp_path, kind):
    key = az._PRIVATE_DIR / "test-key"
    if kind == "absent":
        key.unlink()
    elif kind == "outside":
        outside = tmp_path / "private-lookalike"
        outside.write_bytes(b"fixture-content")
        outside.chmod(0o600)
        monkeypatch.setenv("LEDGERLENS_AZURE_KEY_FILE", str(outside))
    elif kind == "parent_symlink":
        directory = az._PRIVATE_DIR
        directory.rename(tmp_path / "moved-directory")
        directory.symlink_to(tmp_path / "moved-directory", target_is_directory=True)
    elif kind in {"group_read", "readonly"}:
        key.chmod(0o640 if kind == "group_read" else 0o400)
    elif kind in {"symlink", "directory", "fifo"}:
        key.rename(key.with_suffix(".real"))
        if kind == "symlink":
            key.symlink_to(key.with_suffix(".real"))
        elif kind == "directory":
            key.mkdir()
        else:
            os.mkfifo(key, 0o600)
    else:
        key.write_bytes(
            {"oversize": b"x" * 4097, "empty": b"", "multiline": b"one\ntwo", "nonascii": b"\xff"}[kind]
        )
    fails(az, "configuration_error")


@pytest.mark.parametrize(
    "code,error,status",
    [
        (401, None, "authentication_error"),
        (403, None, "permission_denied"),
        (402, None, "quota_exceeded"),
        (429, "insufficient_quota", "quota_exceeded"),
        (429, None, "rate_limited"),
        (400, "OperationNotSupported", "unsupported_model"),
        (404, "DeploymentNotFound", "unsupported_model"),
        (400, "content_filter", "refused"),
        (422, None, "request_rejected"),
        (307, None, "unavailable"),
        (503, None, "unavailable"),
        (504, None, "timeout"),
    ],
)
def test_http_errors_have_fixed_status_and_never_retry_or_follow_location(
    az, monkeypatch, code, error, status
):
    def handle(_):
        return httpx.Response(
            code,
            json={"error": {"code": error, "message": "sensitive upstream detail"}},
            headers={"Location": "https://other.invalid/private"},
        )

    calls = serve(monkeypatch, handle)
    fails(az, status)
    assert [str(req.url) for req in calls] == [URL]


@pytest.mark.parametrize(
    "kind,status",
    [
        ("timeout", "timeout"),
        ("connect", "unavailable"),
        ("refusal", "refused"),
        ("filtered", "refused"),
        ("pending", "incomplete_response"),
        ("partial", "incomplete_response"),
        ("failed", "unavailable"),
        ("tool", "invalid_response"),
        ("two_messages", "invalid_response"),
        ("stored", "invalid_response"),
        ("extra_part", "invalid_response"),
        ("wrong_model", "unsupported_model"),
        ("non_azure_envelope", "invalid_response"),
        ("duplicate", "invalid_response"),
        ("non_finite", "invalid_response"),
        ("overflow", "invalid_response"),
        ("oversize", "invalid_response"),
        ("compressed", "invalid_response"),
        ("wrong_schema", "invalid_response"),
        ("extra_key", "invalid_response"),
    ],
)
def test_only_one_completed_typed_assistant_result_is_returned(az, monkeypatch, kind, status):
    def handle(req):
        obj = answer()
        msg = obj["output"][0]
        if kind in ("timeout", "connect"):
            exc = httpx.ConnectTimeout if kind == "timeout" else httpx.ConnectError
            raise exc("private detail", request=req)
        if kind == "refusal":
            msg["content"] = [{"type": "refusal", "refusal": "private detail"}]
        elif kind == "filtered":
            obj.update(status="incomplete", incomplete_details={"reason": "content_filter"})
        elif kind == "failed":
            obj.update(status="failed", error={"message": "private detail"})
        elif kind == "pending":
            obj["status"] = "in_progress"
        elif kind == "partial":
            msg["status"] = "incomplete"
        elif kind == "tool":
            obj["output"].append({"type": "function_call", "arguments": "private detail"})
        elif kind == "two_messages":
            obj["output"] *= 2
        elif kind == "stored":
            obj["store"] = True
        elif kind == "extra_part":
            msg["content"] *= 2
        elif kind == "wrong_model":
            obj["model"] = "gpt-4.1-mini"
        elif kind == "non_azure_envelope":
            obj = {"model": SNAPSHOT, "choices": [{"message": {"content": "{}"}}]}
        elif kind == "oversize":
            return httpx.Response(200, stream=httpx.ByteStream(b" " * 65536 + b"{}"))
        elif kind == "compressed":
            return httpx.Response(
                200, stream=httpx.ByteStream(b"no decoding"), headers={"Content-Encoding": "gzip"}
            )
        else:
            msg["content"][0]["text"] = {
                "duplicate": '{"topic":"search","topic":"review"}',
                "non_finite": '{"topic":NaN}',
                "overflow": '{"topic":1e999}',
                "wrong_schema": '{"topic":true}',
                "extra_key": '{"topic":"review","note":"private detail"}',
            }[kind]
        return httpx.Response(200, json=obj)

    serve(monkeypatch, handle)
    fails(az, status)


@pytest.mark.parametrize(
    "arg",
    [
        {"input_text": "z" * 32769},
        {"instructions": ""},
        {"input_text": [{"type": "input_file"}]},
        {"name": "bad/name"},
        {"max_output_tokens": True},
        {"max_output_tokens": 0},
        {"max_output_tokens": 65536},
        {"schema": {"type": "object", "additionalProperties": True}},
        {
            "schema": {
                "type": "object",
                "properties": {"v": {"$ref": "https://other.invalid/schema"}},
                "required": ["v"],
                "additionalProperties": False,
            }
        },
    ],
)
def test_invalid_caller_input_never_opens_network_or_secret(az, monkeypatch, arg):
    monkeypatch.setattr(az, "_read_key", lambda _: pytest.fail("read key for invalid arguments"))
    fails(az, "invalid_request", **arg)


def test_exception_does_not_retain_an_upstream_request_or_json_document(az, monkeypatch):
    def private_exception(req):
        raise httpx.ReadTimeout("sensitive upstream diagnostic", request=req)

    for handler in (private_exception, lambda _: httpx.Response(200, content=b'{"private diagnostic')):
        serve(monkeypatch, handler)
        with pytest.raises(az.AzureResponsesError) as caught:
            az.respond_structured(**ARGS)
        assert caught.value.__context__ is None


def test_directory_instead_of_key_does_not_leak_file_descriptors(az, monkeypatch):
    bad = az._PRIVATE_DIR / "not-a-key"
    bad.mkdir()
    monkeypatch.setenv("LEDGERLENS_AZURE_KEY_FILE", str(bad))
    before = len(os.listdir("/proc/self/fd"))
    for _ in range(3):
        fails(az, "configuration_error")
    assert len(os.listdir("/proc/self/fd")) == before


@pytest.mark.parametrize(
    "payload,good",
    [
        ({"intent": "review", "refs": [{"rank": 1, "code": None}], "reply": "ok"}, True),
        ({"intent": "review", "refs": [], "reply": False}, True),
        ({"intent": "review", "refs": [{"rank": True, "code": "A"}], "reply": "ok"}, False),
        ({"intent": "review", "refs": [{"rank": 1, "code": 44}], "reply": False}, False),
        ({"intent": "modify", "refs": [], "reply": False}, False),
        ({"intent": "review", "refs": [], "reply": {"url": "https://example.invalid"}}, False),
    ],
)
def test_closed_assistant_schema_is_checked_locally(az, monkeypatch, payload, good):
    def closed(**props):
        return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}

    schema = closed(
        intent={"type": "string", "enum": ["review", "find"]},
        refs={"type": "array", "items": closed(rank={"type": "integer"}, code={"type": ["string", "null"]})},
        reply={"anyOf": [{"type": "string"}, {"type": "boolean"}]},
    )
    serve(monkeypatch, lambda _: httpx.Response(200, json=answer(json.dumps(payload))))
    if good:
        assert az.respond_structured(**(ARGS | {"schema": schema})) == (payload, SNAPSHOT)
    else:
        fails(az, "invalid_response", schema=schema)
