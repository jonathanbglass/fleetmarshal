"""xAI chat completions client. The transport is fake, so these tests do no network."""

import pytest

from aws_change_tracker.xai import ModelError, XaiInvoker

API_KEY = "xai-test-key"


def test_invoke_posts_chat_completions_and_reads_usage():
    seen = {}

    def transport(method, url, body, headers):
        seen["method"] = method
        seen["url"] = url
        seen["body"] = body
        seen["authorization"] = headers["Authorization"]
        return 200, {
            "choices": [{"message": {"content": "{\"keep\": []}"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3},
        }

    reply = XaiInvoker(API_KEY, transport=transport)(
        "grok-4.20-0309-non-reasoning",
        "system text",
        "user text",
        128,
    )
    assert seen["method"] == "POST"
    assert seen["url"] == "https://api.x.ai/v1/chat/completions"
    assert seen["authorization"] == f"Bearer {API_KEY}"
    assert seen["body"]["model"] == "grok-4.20-0309-non-reasoning"
    assert seen["body"]["temperature"] == 0
    assert seen["body"]["max_tokens"] == 128
    assert seen["body"]["messages"][0] == {"role": "system", "content": "system text"}
    assert reply.text == "{\"keep\": []}"
    assert reply.input_tokens == 12
    assert reply.output_tokens == 3


def test_missing_key_does_not_call_the_api():
    def transport(*_args, **_kwargs):
        raise AssertionError("transport should not be called")

    with pytest.raises(ModelError, match="XAI_API_KEY is unset"):
        XaiInvoker("", transport=transport)("grok-4.20-0309-non-reasoning", "s", "u", 8)


def test_error_redacts_the_api_key():
    def transport(_method, _url, _body, _headers):
        return 401, {"error": {"message": f"rejected {API_KEY}"}}

    with pytest.raises(ModelError) as caught:
        XaiInvoker(API_KEY, transport=transport)("grok-4.20-0309-non-reasoning", "s", "u", 8)
    text = str(caught.value)
    assert API_KEY not in text
    assert "xAI API 401" in text
    assert "[redacted]" in text
