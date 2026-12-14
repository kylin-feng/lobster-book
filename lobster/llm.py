"""OpenAI 兼容接口调用：错误分类、有限重试、可中断流式输出。

本模块不读取全局配置，API Key/Base URL 都由调用方传入，便于离线测试。
"""

import json
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from .config import ConfigError, validate_base_url

STREAM_COMPLETED = "completed"
STREAM_ABORTED = "aborted"
STREAM_ERROR = "error"


class LLMError(RuntimeError):
    def __init__(self, message: str, kind: str = "error", status: Optional[int] = None,
                 retryable: bool = False):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retryable = retryable


def build_chat_url(base_url: str) -> str:
    return validate_base_url(base_url) + "/chat/completions"


def _body_text(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read().decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001 - 读取错误体失败不影响主错误
        return ""


def classify_http_error(status: int, body: str) -> LLMError:
    """把 HTTP 错误翻译成用户能看懂、且不泄露后端细节的提示。"""
    if status == 401:
        return LLMError(
            "API Key 无效或未配置（HTTP 401）。请检查 DEEPSEEK_API_KEY 环境变量。",
            kind="auth", status=status,
        )
    if status == 402:
        msg = body.strip()
        try:
            msg = json.loads(body).get("detail", msg)
        except (ValueError, AttributeError):
            pass
        if "free_limit_reached" in str(msg) or "免费" in str(msg):
            return LLMError("免费额度已用完，请更换 API Key 或检查账户余额。",
                            kind="quota", status=status)
        return LLMError(f"账户额度不足（HTTP 402）：{str(msg)[:120]}",
                        kind="quota", status=status)
    if status == 429:
        return LLMError("请求过于频繁（HTTP 429），请稍后重试。",
                        kind="rate_limit", status=status, retryable=True)
    if 500 <= status <= 599:
        return LLMError(f"模型服务端错误（HTTP {status}），请稍后重试。",
                        kind="server", status=status, retryable=True)
    return LLMError(f"HTTP {status}: {body[:160]}", kind="http", status=status)


def _check_credentials(api_key: str, base_url: str) -> str:
    key = (api_key or "").strip()
    if not key:
        raise LLMError("未配置 API Key。请设置 DEEPSEEK_API_KEY 环境变量后重启应用。",
                       kind="auth")
    try:
        return build_chat_url(base_url)
    except ConfigError as exc:
        raise LLMError(str(exc), kind="config") from exc


def _post(url: str, api_key: str, payload: dict, timeout: int,
          urlopen: Callable) -> urllib.request.Request:
    data = json.dumps(payload).encode("utf-8")
    return urllib.request.Request(
        url, data=data,
        headers={
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json",
        },
        method="POST",
    )


def llm_call(api_key: str, base_url: str, model: str, messages: list, timeout: int = 30,
             max_tokens: int = 1024, *, urlopen: Optional[Callable] = None,
             retries: int = 2, sleep: Callable[[float], None] = time.sleep) -> str:
    """非流式调用，返回完整文本。网络/5xx/429 做有限退避重试。"""
    url = _check_credentials(api_key, base_url)
    opener = urlopen or urllib.request.urlopen
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "max_tokens": max_tokens,
    }
    attempts = max(0, int(retries)) + 1
    last_error: Optional[LLMError] = None
    for attempt in range(attempts):
        try:
            req = _post(url, api_key, payload, timeout, opener)
            with opener(req, timeout=timeout) as response:
                raw = response.read()
            parsed = json.loads(raw.decode("utf-8"))
            content = parsed["choices"][0]["message"]["content"]
            return content if isinstance(content, str) else str(content or "")
        except urllib.error.HTTPError as exc:
            err = classify_http_error(exc.code, _body_text(exc))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", None) or exc
            err = LLMError(f"网络连接失败：{reason}", kind="network", retryable=True)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"接口响应格式异常：{exc}", kind="protocol") from exc
        last_error = err
        if err.retryable and attempt + 1 < attempts:
            sleep(0.5 * (2 ** attempt))
            continue
        raise err
    raise last_error or LLMError("请求失败", kind="error")


def llm_stream(api_key: str, base_url: str, model: str, messages: list,
               on_chunk: Callable[[str], None], on_done: Callable[[], None],
               on_error: Callable[[str], None], stop_flag=None,
               *, timeout: int = 25, max_tokens: int = 4096,
               urlopen: Optional[Callable] = None,
               clock: Callable[[], float] = time.monotonic) -> str:
    """流式调用，返回 STREAM_COMPLETED / STREAM_ABORTED / STREAM_ERROR。

    被停止时**不会**调用 on_done，调用方据此可以丢弃不完整章节。
    """
    try:
        url = _check_credentials(api_key, base_url)
    except LLMError as exc:
        on_error(str(exc))
        return STREAM_ERROR

    opener = urlopen or urllib.request.urlopen
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "max_tokens": max_tokens,
    }
    req = _post(url, api_key, payload, timeout, opener)
    chunks = 0
    aborted = False
    started = clock()
    try:
        with opener(req, timeout=timeout) as response:
            for raw in response:
                if stop_flag is not None and stop_flag.is_set():
                    aborted = True
                    break
                if clock() - started > timeout:
                    on_error("请求超时，服务器长时间无响应，请重试。")
                    return STREAM_ERROR
                started = clock()
                line = raw.decode("utf-8", errors="ignore").strip() if isinstance(raw, bytes) else str(raw).strip()
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                try:
                    delta = json.loads(chunk)["choices"][0]["delta"].get("content", "")
                except (ValueError, KeyError, IndexError, TypeError):
                    continue
                if delta:
                    chunks += 1
                    on_chunk(delta)
    except urllib.error.HTTPError as exc:
        on_error(str(classify_http_error(exc.code, _body_text(exc))))
        return STREAM_ERROR
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", None) or exc
        on_error(f"网络连接失败：{reason}")
        return STREAM_ERROR
    except Exception as exc:  # noqa: BLE001 - 读流异常也要回到 UI
        on_error(f"读取响应失败：{exc}")
        return STREAM_ERROR

    if aborted:
        return STREAM_ABORTED
    if chunks == 0:
        on_error("模型没有返回任何内容，请重试。")
        return STREAM_ERROR
    on_done()
    return STREAM_COMPLETED