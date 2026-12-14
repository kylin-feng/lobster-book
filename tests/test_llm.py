"""LLM 客户端测试：全部使用假 urlopen，不联网。"""

import io
import json
import threading
import urllib.error

import pytest

from lobster.llm import (
    STREAM_ABORTED,
    STREAM_COMPLETED,
    STREAM_ERROR,
    LLMError,
    classify_http_error,
    llm_call,
    llm_stream,
)


class FakeResponse:
    def __init__(self, data: bytes = b"", lines=None):
        self._data = data
        self._lines = lines or []
        self.closed = False

    def read(self):
        return self._data

    def __iter__(self):
        return iter(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True
        return False


def http_error(code: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.example/chat", code, "err", None, io.BytesIO(body))


def opener_sequence(items):
    calls = []

    def opener(request, timeout=None):
        calls.append((request, timeout))
        item = items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    return opener, calls


def success_body(text="hello"):
    return json.dumps({"choices": [{"message": {"content": text}}]}).encode()


def sse_lines(*chunks):
    lines = []
    for chunk in chunks:
        lines.append(("data: " + json.dumps({"choices": [{"delta": {"content": chunk}}]}) + "\n").encode())
    lines.append(b"data: [DONE]\n")
    return lines


def test_llm_call_success():
    opener, calls = opener_sequence([FakeResponse(success_body("正文"))])
    result = llm_call("key", "https://api.deepseek.com", "deepseek-chat",
                      [{"role": "user", "content": "hi"}], urlopen=opener)
    assert result == "正文"
    assert len(calls) == 1


def test_missing_key_fails_before_request():
    opener, calls = opener_sequence([])
    with pytest.raises(LLMError) as info:
        llm_call("", "https://api.deepseek.com", "m", [], urlopen=opener)
    assert info.value.kind == "auth"
    assert calls == []


def test_remote_http_base_url_rejected():
    with pytest.raises(LLMError) as info:
        llm_call("key", "http://example.com", "m", [], urlopen=lambda *a, **k: None)
    assert info.value.kind == "config"


def test_401_message_is_explicit():
    opener, calls = opener_sequence([http_error(401)])
    with pytest.raises(LLMError) as info:
        llm_call("key", "https://api.deepseek.com", "m", [], urlopen=opener, retries=0)
    assert "API Key" in str(info.value)
    assert info.value.status == 401
    assert len(calls) == 1


def test_429_retries_then_succeeds():
    opener, calls = opener_sequence([http_error(429), FakeResponse(success_body("ok"))])
    sleeps = []
    result = llm_call("key", "https://api.deepseek.com", "m", [],
                      urlopen=opener, retries=1, sleep=sleeps.append)
    assert result == "ok"
    assert len(calls) == 2
    assert sleeps == [0.5]


def test_401_does_not_retry():
    opener, calls = opener_sequence([http_error(401)])
    with pytest.raises(LLMError):
        llm_call("key", "https://api.deepseek.com", "m", [],
                 urlopen=opener, retries=3, sleep=lambda _: None)
    assert len(calls) == 1


def test_protocol_error_raised():
    opener, _ = opener_sequence([FakeResponse(b"not-json")])
    with pytest.raises(LLMError) as info:
        llm_call("key", "https://api.deepseek.com", "m", [], urlopen=opener)
    assert info.value.kind == "protocol"


def test_classify_http_error_kinds():
    assert classify_http_error(429, "").retryable is True
    assert classify_http_error(503, "").retryable is True
    assert classify_http_error(400, "bad").retryable is False
    assert "API Key" in str(classify_http_error(401, ""))


def test_stream_completed():
    chunks = []
    errors = []
    done = []
    opener, _ = opener_sequence([FakeResponse(lines=sse_lines("A", "B"))])
    status = llm_stream("key", "https://api.deepseek.com", "m", [],
                        chunks.append, lambda: done.append(True), errors.append,
                        urlopen=opener)
    assert status == STREAM_COMPLETED
    assert chunks == ["A", "B"]
    assert done == [True]
    assert errors == []


def test_stream_stop_discards_and_does_not_call_done():
    chunks = []
    errors = []
    done = []
    stop = threading.Event()

    def on_chunk(chunk):
        chunks.append(chunk)
        stop.set()

    opener, _ = opener_sequence([FakeResponse(lines=sse_lines("A", "B"))])
    status = llm_stream("key", "https://api.deepseek.com", "m", [],
                        on_chunk, lambda: done.append(True), errors.append,
                        stop_flag=stop, urlopen=opener)
    assert status == STREAM_ABORTED
    assert chunks == ["A"]
    assert done == []
    assert errors == []


def test_stream_stop_before_first_chunk():
    stop = threading.Event()
    stop.set()
    done = []
    opener, _ = opener_sequence([FakeResponse(lines=sse_lines("A"))])
    status = llm_stream("key", "https://api.deepseek.com", "m", [],
                        lambda c: None, lambda: done.append(True), lambda e: None,
                        stop_flag=stop, urlopen=opener)
    assert status == STREAM_ABORTED
    assert done == []


def test_stream_http_error_reports_message():
    errors = []
    opener, _ = opener_sequence([http_error(401)])
    status = llm_stream("key", "https://api.deepseek.com", "m", [],
                        lambda c: None, lambda: None, errors.append, urlopen=opener)
    assert status == STREAM_ERROR
    assert len(errors) == 1
    assert "API Key" in errors[0]


def test_stream_missing_key_reports_without_request():
    errors = []
    opened = []
    status = llm_stream("", "https://api.deepseek.com", "m", [],
                        lambda c: None, lambda: None, errors.append,
                        urlopen=lambda *a, **k: opened.append(1))
    assert status == STREAM_ERROR
    assert errors and "API Key" in errors[0]
    assert opened == []


def test_stream_empty_content_is_error():
    errors = []
    opener, _ = opener_sequence([FakeResponse(lines=[b"data: [DONE]\n"])])
    status = llm_stream("key", "https://api.deepseek.com", "m", [],
                        lambda c: None, lambda: None, errors.append, urlopen=opener)
    assert status == STREAM_ERROR
    assert "没有返回" in errors[0]