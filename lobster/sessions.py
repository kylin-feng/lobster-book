"""断点续写存档：JSON 原子写入用户目录，不放入仓库。"""

import hashlib
import json
import os
from typing import Mapping, Optional

from .defaults import BOOK_SCALES, DEFAULT_WORLD, GENRES, STYLES
from .store import safe_filename, write_text_atomic

SESSION_STEM_LIMIT = 50


def session_has_progress(session: Optional[Mapping]) -> bool:
    if not isinstance(session, Mapping):
        return False
    paths = session.get("written_paths")
    return isinstance(paths, list) and bool(paths)


def task_session_key(title: str, task_id) -> str:
    """定时任务使用独立断点键，避免与同名人工写作互相覆盖/清理。"""
    return f"{title}__task_{task_id}"


def migrate_legacy_session(title: str, scoped_key: str, task_id,
                           base_dir: Optional[str] = None) -> str:
    """兼容旧断点：仅当 title-only session 记录的 task_id 匹配时才复制。

    旧版本没有 task_id 的 title-only 断点可能是人工写作，不能自动接管，
    否则定时任务会写成另一本书并清掉人工断点。
    """
    if session_has_progress(load_session(scoped_key, base_dir)):
        return scoped_key
    legacy = load_session(title, base_dir)
    if session_has_progress(legacy) and str(legacy.get("task_id", "")) == str(task_id):
        save_session(scoped_key, legacy, base_dir)
    return scoped_key


def restore_resume_fields(session: Mapping, fallbacks: Mapping) -> dict:
    """用断点里的元数据恢复续写上下文，并对白名单/类型做校验。"""
    session = session if isinstance(session, Mapping) else {}
    fallbacks = fallbacks if isinstance(fallbacks, Mapping) else {}

    def _text(key, fallback, allowed=None):
        value = session.get(key)
        if not isinstance(value, str):
            return fallback
        value = value.strip()
        if not value:
            return fallback
        if allowed is not None and value not in allowed:
            return fallback
        return value

    default_genre = fallbacks.get("genre") if fallbacks.get("genre") in GENRES else GENRES[0]
    default_style = fallbacks.get("style") if fallbacks.get("style") in STYLES else STYLES[0]
    default_scale = fallbacks.get("scale_key")
    if default_scale not in BOOK_SCALES:
        default_scale = next(iter(BOOK_SCALES))
    title = _text("title", fallbacks.get("title") or "")
    if not title:
        title = "未命名书籍"

    world = fallbacks.get("world")
    world = dict(world) if isinstance(world, Mapping) else dict(DEFAULT_WORLD)
    saved_world = session.get("world")
    if isinstance(saved_world, Mapping):
        for key in DEFAULT_WORLD:
            value = saved_world.get(key)
            if isinstance(value, str):
                world[key] = value
    return {
        "title": title,
        "genre": _text("genre", default_genre, GENRES),
        "style": _text("style", default_style, STYLES),
        "brief": _text("brief", fallbacks.get("brief") or ""),
        "scale_key": _text("scale_key", default_scale, BOOK_SCALES),
        "world": world,
    }


def session_dir(base_dir: Optional[str] = None) -> str:
    if base_dir:
        directory = base_dir
    else:
        directory = os.getenv("LOBSTER_SESSION_DIR", "").strip()
        if not directory:
            directory = os.path.join(os.path.expanduser("~"), ".lobster_sessions")
    os.makedirs(directory, exist_ok=True)
    return directory


def session_filename(key: str) -> str:
    """把断点键转成文件名；超长键追加完整键的短哈希，避免后缀被截断。

    定时任务键（__task_<id>）与队列键（__<job_id>）的后缀位于书名之后，
    旧实现整体截断 50 字符会让长书名任务共用同一个断点文件。
    短键保持旧文件名，已有断点无需迁移。
    """
    full = safe_filename(key, 4096)
    if len(full) <= SESSION_STEM_LIMIT:
        return f"{full}.json"
    digest = hashlib.sha256((key or "book").encode("utf-8")).hexdigest()[:10]
    return f"{full[:SESSION_STEM_LIMIT]}-{digest}.json"


def session_path(title: str, base_dir: Optional[str] = None) -> str:
    return os.path.join(session_dir(base_dir), session_filename(title))


def save_session(title: str, payload: dict, base_dir: Optional[str] = None) -> str:
    path = session_path(title, base_dir)
    write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2))
    return path


def load_session(title: str, base_dir: Optional[str] = None) -> dict:
    path = session_path(title, base_dir)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def clear_session(title: str, base_dir: Optional[str] = None) -> bool:
    try:
        os.remove(session_path(title, base_dir))
        return True
    except OSError:
        return False