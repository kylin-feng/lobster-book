"""定时任务纯逻辑：全周映射、单次触发、补跑、参数校验。"""

import datetime

import pytest

from lobster.defaults import BOOK_SCALES
from lobster.scheduler import (
    mark_finished,
    mark_started,
    new_task,
    normalize_repeat,
    normalize_task_fields,
    normalize_time,
    reset_stale_tasks,
    should_trigger,
)


def dt(text):
    return datetime.datetime.strptime(text, "%Y-%m-%d %H:%M")


def make_task(**kwargs):
    task = {
        "id": "t1", "enabled": True, "time": "08:00", "repeat": "每天",
        "last_run": "", "status": "待机", "created_at": "2026-01-01T07:00",
    }
    task.update(kwargs)
    return task


def test_normalize_time():
    assert normalize_time("8:00") == "08:00"
    assert normalize_time("08：30") == "08:30"
    assert normalize_time("8点") == "08:00"
    assert normalize_time("8点5分") == "08:05"
    with pytest.raises(ValueError):
        normalize_time("25:00")
    with pytest.raises(ValueError):
        normalize_time("abc")


def test_normalize_repeat_all_weekdays():
    expected = ["每周一", "每周二", "每周三", "每周四", "每周五", "每周六", "每周日"]
    assert [normalize_repeat(x) for x in expected] == expected
    assert normalize_repeat("周三") == "每周三"
    assert normalize_repeat("周天") == "每周日"
    assert normalize_repeat("每日") == "每天"
    assert normalize_repeat("一次") == "仅一次"
    with pytest.raises(ValueError):
        normalize_repeat("每小时")


def test_daily_triggers_once_per_minute():
    task = make_task(last_run="2026-01-01T08:00")
    assert should_trigger(task, dt("2026-01-01 08:00")) is False
    assert should_trigger(task, dt("2026-01-01 08:01")) is False


def test_daily_first_run_grace():
    task = make_task()
    assert should_trigger(task, dt("2026-01-01 07:59")) is False
    assert should_trigger(task, dt("2026-01-01 08:00")) is True
    assert should_trigger(task, dt("2026-01-01 08:09")) is True
    assert should_trigger(task, dt("2026-01-01 08:11")) is False


def test_daily_catch_up_after_restart():
    task = make_task(last_run="2026-01-01T08:00")
    assert should_trigger(task, dt("2026-01-02 10:00")) is True


def test_weekly_all_days_and_catch_up():
    wednesday = make_task(repeat="每周三")
    assert should_trigger(wednesday, dt("2026-01-07 08:00")) is True
    assert should_trigger(wednesday, dt("2026-01-07 07:50")) is False
    assert should_trigger(wednesday, dt("2026-01-08 08:00")) is False  # 首次错过超过宽限

    caught_up = make_task(repeat="每周三", last_run="2025-12-31T08:00")
    assert should_trigger(caught_up, dt("2026-01-08 09:00")) is True


def test_once_task_rolls_to_next_day_if_created_after_time():
    task = make_task(repeat="仅一次", created_at="2026-01-01T09:00")
    assert should_trigger(task, dt("2026-01-01 08:00")) is False
    assert should_trigger(task, dt("2026-01-02 08:00")) is True


def test_disabled_and_invalid_tasks_never_trigger():
    assert should_trigger(make_task(enabled=False), dt("2026-01-01 08:00")) is False
    assert should_trigger(make_task(time="bad"), dt("2026-01-01 08:00")) is False


def test_normalize_task_fields_defaults_and_clamps():
    fields = normalize_task_fields({
        "title": "  ", "genre": "未知", "style": "未知",
        "chapters": "999", "time": "25:00", "repeat": "每小时",
    })
    assert fields["title"] == "未命名"
    assert fields["genre"] == "个人成长"
    assert fields["style"] == "轻松易读"
    assert fields["chapters"] == 100
    assert fields["time"] == "08:00"
    assert fields["repeat"] == "每天"


def test_new_task_has_unique_uuid_ids():
    first = new_task({"title": "A"})
    second = new_task({"title": "B"})
    assert first["id"] != second["id"]
    assert len(first["id"]) == 32


def test_mark_started_finished_and_stale_reset():
    task = new_task({"title": "A", "repeat": "仅一次"})
    mark_started(task, dt("2026-01-01 08:00"))
    assert task["last_run"] == "2026-01-01T08:00"
    assert task["status"] == "运行中"
    mark_finished(task, True)
    assert task["status"] == "完成"
    assert task["enabled"] is False
    stale = {"status": "运行中", "time": "08:00", "repeat": "每天",
             "enabled": True, "last_run": "2026-01-01T08:00", "id": "s1"}
    assert reset_stale_tasks([stale]) is True
    assert stale["status"] == "待机"
    assert stale["retry_pending"] is True
    assert should_trigger(stale, dt("2026-01-01 10:00")) is True
    mark_started(stale, dt("2026-01-01 10:00"))
    assert "retry_pending" not in stale
    mark_finished(stale, True)
    assert reset_stale_tasks([stale]) is False


@pytest.mark.parametrize("chapters,target", [(5, "短书    约5万字"), (12, "中篇   约10万字")])
def test_scale_mapping(chapters, target):
    from lobster.defaults import scale_key_for_chapters
    assert scale_key_for_chapters(chapters) in BOOK_SCALES
    assert scale_key_for_chapters(chapters) == target