"""本地数据读写：原子替换、损坏备份、API Key 不落盘。"""

import copy
import json
import logging
import os
import re
import tempfile
import threading
import time
from typing import Mapping, Optional

logger = logging.getLogger(__name__)

_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: str) -> threading.RLock:
    key = os.path.abspath(path)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


SENSITIVE_KEYS = ("api_key", "device_id", "proxy", "plaza_books")

# 无法解析的损坏备份没有 JSON 结构可用，只能按文本清理敏感值。
_REDACT_KEY_NAMES = r"(?:api[_-]?key|device[_-]?id|proxy|plaza[_-]?books|pwd|password)"
_REDACT_QUOTED_RE = re.compile(
    rf"(?i)({_REDACT_KEY_NAMES}[\"']?\s*[:=]\s*)([\"'])(?:(?!\2).)*\2")
_REDACT_UNQUOTED_RE = re.compile(
    rf"(?i)({_REDACT_KEY_NAMES}[\"']?\s*[:=]\s*)(?![\"'])([^\s,}}\]]+)")
_REDACT_TOKEN_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")


def _read_text_any(path: str) -> str:
    """按 BOM 识别 UTF-8/UTF-16/UTF-32，避免损坏备份里的 Key 因编码漏检。"""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"):
        return raw.decode("utf-32", errors="replace")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def redact_sensitive_text(text: str) -> str:
    """清理损坏文本里的 API Key / 设备 ID / 代理等敏感值（尽力而为）。"""
    text = text.replace("\x00", "")
    text = _REDACT_QUOTED_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}<redacted>{m.group(2)}", text)
    text = _REDACT_UNQUOTED_RE.sub(lambda m: f"{m.group(1)}<redacted>", text)
    return _REDACT_TOKEN_RE.sub("sk-<redacted>", text)


def _backup_corrupt(path: str) -> Optional[str]:
    """把损坏/非法配置另存为 600 权限备份，并移除活动文件。

    - 可解析为 dict 的备份会剔除非必要的敏感键；
    - 不可解析或非 dict 的备份按文本脱敏，避免旧 Key 残留在 .bak 中。
    """
    if not os.path.exists(path):
        return None
    backup = f"{path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}.bak"
    try:
        loaded = None
        raw_text = None
        try:
            raw_text = _read_text_any(path)
        except OSError:
            raw_text = None
        if raw_text is not None:
            try:
                loaded = json.loads(raw_text)
            except ValueError:
                loaded = None
        if isinstance(loaded, dict):
            payload = {k: v for k, v in loaded.items() if k not in SENSITIVE_KEYS}
            with open(backup, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.remove(path)
        elif raw_text is not None:
            with open(backup, "w", encoding="utf-8") as f:
                f.write(redact_sensitive_text(raw_text))
            os.remove(path)
        else:
            os.replace(path, backup)
        try:
            os.chmod(backup, 0o600)
        except OSError:
            pass
        logger.warning("损坏的配置文件已备份到 %s", backup)
        return backup
    except OSError as exc:
        logger.warning("无法备份损坏的配置文件 %s: %s", path, exc)
        return None


def _is_dict_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def _sanitize_saved(saved: dict, defaults: dict) -> tuple:
    """逐字段校验合法 JSON 的结构；返回 (清洗后的数据, 是否有字段非法)。"""
    data = copy.deepcopy(defaults)
    invalid = False

    for field in ("model", "base_url", "api_key", "soul"):
        if field not in saved:
            continue
        value = saved[field]
        if isinstance(value, str):
            data[field] = value
        else:
            invalid = True

    if "tasks" in saved:
        tasks = saved["tasks"]
        if _is_dict_list(tasks):
            data["tasks"] = tasks
        else:
            invalid = True
    if "skills" in saved:
        skills = saved["skills"]
        if _is_dict_list(skills) and all(
                isinstance(item.get("id"), int) and isinstance(item.get("name"), str)
                and isinstance(item.get("prompt"), str) for item in skills):
            data["skills"] = skills
        else:
            invalid = True
    if "purchased" in saved:
        purchased = saved["purchased"]
        if isinstance(purchased, list) and all(isinstance(x, int) for x in purchased):
            data["purchased"] = purchased
        else:
            invalid = True
    if "world" in saved:
        world = saved["world"]
        if isinstance(world, dict):
            merged = copy.deepcopy(defaults.get("world", {}))
            for key, value in world.items():
                if isinstance(key, str) and isinstance(value, str):
                    merged[key] = value
                else:
                    invalid = True
            data["world"] = merged
        else:
            invalid = True

    # 只保留白名单字段；未知/旧版敏感键（device_id、proxy、plaza_books 等）不写回。
    known = {"model", "base_url", "api_key", "soul", "tasks", "skills", "purchased", "world"}
    if any(key not in known for key in saved):
        invalid = True
    return data, invalid


def load_data(path: str, defaults: Optional[dict] = None,
              env: Optional[Mapping[str, str]] = None,
              backups: Optional[list] = None) -> dict:
    """读取 lobster_data.json。

    - 文件损坏或字段类型非法：备份为 *.corrupt-*.bak 后回退默认值；
    - API Key 优先级：DEEPSEEK_API_KEY > 文件中旧的 api_key（兼容）；
    - 缺失的 soul/skills/world 使用传入默认值；
    - 本次新建的备份路径会追加到 backups（仅用于启动提示）。
    """
    from .config import resolve_api_key

    defaults = defaults or {}
    saved = {}
    backup_made = False
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                saved = loaded
            else:
                backup = _backup_corrupt(path)
                backup_made = backup is not None
                if backups is not None and backup:
                    backups.append(backup)
        except (OSError, ValueError):
            backup = _backup_corrupt(path)
            backup_made = backup is not None
            if backups is not None and backup:
                backups.append(backup)

    if saved:
        data, invalid = _sanitize_saved(saved, defaults)
        if invalid:
            backup = _backup_corrupt(path)
            backup_made = backup is not None
            if backups is not None and backup:
                backups.append(backup)
    else:
        data = copy.deepcopy(defaults)

    saved_key = saved.get("api_key") if isinstance(saved.get("api_key"), str) else ""
    data["api_key"] = resolve_api_key(saved_key, env)
    if backup_made:
        # 立即把清洗后的合法字段写回活动文件，避免下次启动只剩默认值。
        try:
            save_data(data, path)
        except OSError as exc:
            logger.warning("写回清洗后的配置失败 %s: %s", path, exc)
    return data


def data_lock(path: str) -> object:
    """返回该数据文件对应的共享锁；修改-快照-写盘可复用它串行化。"""
    return _lock_for(path)


def save_data(data: dict, path: str, lock: Optional[object] = None) -> str:
    """原子写 JSON；api_key 永远不会写入磁盘。

    deepcopy 在锁内执行：并发保存时后进入的线程会拿到最新快照，
    不会用旧快照覆盖新状态。
    """
    lock = lock or _lock_for(path)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with lock:
        payload = copy.deepcopy(data)
        for key in SENSITIVE_KEYS:
            payload.pop(key, None)
        fd, tmp = tempfile.mkstemp(prefix=".lobster-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return path


def safe_filename(title: str, limit: int = 60) -> str:
    safe = "".join(c if (c.isalnum() or c in "-_ ") else "_" for c in (title or "book")).strip()
    safe = "_".join(safe.split())
    return (safe or "book")[:limit]


def _write_text_exclusive(path: str, text: str) -> None:
    """以 O_EXCL 创建文件，已存在则抛 FileExistsError，避免并发覆盖。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def save_book_text(title: str, text: str, books_dir: str, suffix: str = "") -> str:
    """把成书正文保存为 Markdown，返回路径。

    不同标题 sanitize 后可能同名；这里加可选 job id 后缀，目标已存在时自动编号。
    使用 O_EXCL 创建目标，并发保存也不会互相覆盖。
    """
    os.makedirs(books_dir, exist_ok=True)
    stem = safe_filename(title)
    if suffix:
        stem = f"{stem}_{safe_filename(suffix, 12)}"
    counter = 1
    while True:
        name = f"{stem}.md" if counter == 1 else f"{stem}-{counter}.md"
        path = os.path.join(books_dir, name)
        try:
            _write_text_exclusive(path, text)
            return path
        except FileExistsError:
            counter += 1


def write_text_atomic(path: str, text: str) -> str:
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    with _lock_for(path):
        fd, tmp = tempfile.mkstemp(prefix=".lobster-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return path