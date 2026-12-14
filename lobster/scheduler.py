"""定时任务：时间规范化、重复规则、单次触发与崩溃恢复。"""

import datetime
import re
import uuid
from typing import Optional

from .defaults import GENRES, STYLES

WEEKDAYS = [
    ("每周一", 0), ("每周二", 1), ("每周三", 2), ("每周四", 3),
    ("每周五", 4), ("每周六", 5), ("每周日", 6),
]
WEEKDAY_MAP = dict(WEEKDAYS)
REPEAT_CHOICES = ["每天", "仅一次"] + [name for name, _ in WEEKDAYS]
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
CN_TIME_RE = re.compile(r"^(\d{1,2})点(?:(\d{1,2})分?)?$")
LAST_RUN_FORMAT = "%Y-%m-%dT%H:%M"
FIRST_RUN_GRACE_MINUTES = 10


def normalize_time(value) -> str:
    """把 8:00 / 08：00 / 8点 / 8点30分 规范成 HH:MM。"""
    raw = str(value or "").strip().replace("：", ":")
    match = TIME_RE.match(raw)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
    else:
        match = CN_TIME_RE.match(raw)
        if not match:
            raise ValueError(f"无法识别时间：{value!r}（请使用 HH:MM）")
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出范围：{value!r}")
    return f"{hour:02d}:{minute:02d}"


def normalize_repeat(value) -> str:
    raw = str(value or "").strip()
    aliases = {
        "每天": "每天", "每日": "每天", "天天": "每天", "daily": "每天",
        "仅一次": "仅一次", "一次": "仅一次", "只一次": "仅一次", "once": "仅一次",
    }
    if raw in aliases:
        return aliases[raw]
    if raw in WEEKDAY_MAP:
        return raw
    match = re.match(r"^周([一二三四五六日天])$", raw)
    if match:
        name = "每周" + ("日" if match.group(1) == "天" else match.group(1))
        if name in WEEKDAY_MAP:
            return name
    raise ValueError(f"无法识别重复规则：{value!r}")


def normalize_task_fields(parsed: dict, default_time: str = "08:00") -> dict:
    """校验 LLM 解析结果，返回可安全写入的任务字段。"""
    parsed = parsed if isinstance(parsed, dict) else {}
    title = str(parsed.get("title") or "").strip() or "未命名"
    genre = str(parsed.get("genre") or "").strip()
    if genre not in GENRES:
        genre = "个人成长"
    style = str(parsed.get("style") or "").strip()
    if style not in STYLES:
        style = "轻松易读"
    try:
        chapters = int(parsed.get("chapters", 5))
    except (TypeError, ValueError):
        chapters = 5
    chapters = max(1, min(chapters, 100))
    try:
        run_time = normalize_time(parsed.get("time") or default_time)
    except ValueError:
        run_time = normalize_time(default_time)
    try:
        repeat = normalize_repeat(parsed.get("repeat") or "每天")
    except ValueError:
        repeat = "每天"
    return {
        "title": title,
        "genre": genre,
        "style": style,
        "chapters": chapters,
        "time": run_time,
        "repeat": repeat,
    }


def new_task(parsed: dict, now: Optional[datetime.datetime] = None) -> dict:
    now = now or datetime.datetime.now()
    fields = normalize_task_fields(parsed)
    return {
        "id": uuid.uuid4().hex,
        "title": fields["title"],
        "genre": fields["genre"],
        "style": fields["style"],
        "chapters": fields["chapters"],
        "time": fields["time"],
        "repeat": fields["repeat"],
        "status": "待机",
        "enabled": True,
        "created_at": now.strftime(LAST_RUN_FORMAT),
        "last_run": "",
    }


def _parse_last_run(value) -> Optional[datetime.datetime]:
    if not value:
        return None
    try:
        return datetime.datetime.strptime(str(value), LAST_RUN_FORMAT)
    except ValueError:
        try:
            return datetime.datetime.fromisoformat(str(value))
        except ValueError:
            return None


def _scheduled_for(task: dict, now: datetime.datetime) -> Optional[datetime.datetime]:
    try:
        run_time = normalize_time(task.get("time"))
    except ValueError:
        return None
    try:
        repeat = normalize_repeat(task.get("repeat"))
    except ValueError:
        return None
    hour, minute = int(run_time[:2]), int(run_time[3:])
    if repeat == "每天":
        return now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if repeat == "仅一次":
        # 仅一次任务安排在创建当天（若创建时已过点，则顺延到次日）。
        created = _parse_last_run(task.get("created_at"))
        base_date = created.date() if created else now.date()
        scheduled = datetime.datetime.combine(base_date, datetime.time(hour, minute))
        if created is not None and scheduled < created:
            scheduled += datetime.timedelta(days=1)
        return scheduled
    weekday = WEEKDAY_MAP.get(repeat)
    if weekday is None:
        return None
    days_since = (now.weekday() - weekday) % 7
    day = now.date() - datetime.timedelta(days=days_since)
    return datetime.datetime.combine(day, datetime.time(hour, minute))


def should_trigger(task: dict, now: datetime.datetime) -> bool:
    """是否应在当前时刻触发。

    - 同一分钟内只触发一次（last_run 精确到分钟）；
    - 有历史 last_run 时支持补跑（应用重启后跨过执行时刻仍会补一次）；
    - 从未运行过时只给 10 分钟宽限，避免启动应用就补跑当天所有旧任务。
    """
    if not isinstance(task, dict) or not task.get("enabled", True):
        return False
    scheduled = _scheduled_for(task, now)
    if scheduled is None:
        return False
    if task.get("retry_pending"):
        # 上次运行/排队时应用崩溃：启动后立即补跑一次。
        return now >= scheduled
    last_run = _parse_last_run(task.get("last_run"))
    if last_run is not None and last_run >= scheduled:
        return False
    if now < scheduled:
        return False
    if last_run is None:
        return now - scheduled <= datetime.timedelta(minutes=FIRST_RUN_GRACE_MINUTES)
    return True


def mark_started(task: dict, now: Optional[datetime.datetime] = None) -> dict:
    now = now or datetime.datetime.now()
    task["last_run"] = now.strftime(LAST_RUN_FORMAT)
    task["status"] = "运行中"
    task.pop("retry_pending", None)
    return task


def mark_finished(task: dict, success: bool, now: Optional[datetime.datetime] = None) -> dict:
    task["status"] = "完成" if success else "已停止"
    if task.get("repeat") == "仅一次" and success:
        task["enabled"] = False
    return task


def reset_stale_tasks(tasks: list) -> bool:
    """把上次崩溃遗留的“运行中/排队中”恢复为待机，并标记补跑。"""
    if not isinstance(tasks, list):
        return False
    changed = False
    for task in tasks:
        if not isinstance(task, dict):
            continue
        if task.get("status") in ("运行中", "排队中"):
            task["status"] = "待机"
            task["retry_pending"] = True
            changed = True
    return changed


def due_tasks(tasks: list, now: datetime.datetime) -> list:
    return [task for task in tasks if should_trigger(task, now)]