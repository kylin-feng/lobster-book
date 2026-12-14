"""断点存档路径与读写。"""

import json
import os

from lobster.sessions import (
    clear_session,
    load_session,
    migrate_legacy_session,
    restore_resume_fields,
    save_session,
    session_has_progress,
    session_path,
    task_session_key,
)


def test_session_roundtrip_and_clear(tmp_path):
    payload = {"title": "我的书", "written_paths": ["第一章"], "book_text": "# 正文"}
    path = save_session("我的书", payload, str(tmp_path))
    assert os.path.exists(path)
    assert load_session("我的书", str(tmp_path)) == payload
    assert clear_session("我的书", str(tmp_path)) is True
    assert load_session("我的书", str(tmp_path)) == {}
    assert clear_session("我的书", str(tmp_path)) is False


def test_session_name_is_sanitized(tmp_path):
    path = session_path("a/b:c", str(tmp_path))
    assert os.path.basename(path) == "a_b_c.json"


def test_corrupt_session_returns_empty(tmp_path):
    path = session_path("坏档", str(tmp_path))
    with open(path, "w", encoding="utf-8") as f:
        f.write("{oops")
    assert load_session("坏档", str(tmp_path)) == {}


def test_non_dict_session_returns_empty(tmp_path):
    path = session_path("数组", str(tmp_path))
    with open(path, "w", encoding="utf-8") as f:
        json.dump([1, 2], f)
    assert load_session("数组", str(tmp_path)) == {}


def test_session_has_progress():
    assert session_has_progress({}) is False
    assert session_has_progress({"written_paths": []}) is False
    assert session_has_progress({"written_paths": ["第一章"]}) is True
    assert session_has_progress(None) is False


def test_restore_resume_fields_uses_session_metadata():
    session = {
        "title": "长篇小说",
        "genre": "小说/故事",
        "style": "故事驱动",
        "brief": "原本的简介",
        "scale_key": "长篇   约20万字",
        "world": {"characters": "阿甲", "locations": "海边", "plot": "", "rules": "", "misc": ""},
        "written_paths": ["第一章 > 第一节"],
    }
    fields = restore_resume_fields(session, {
        "title": "默认书名", "genre": "个人成长", "style": "轻松易读",
        "brief": "", "scale_key": "小册子  约1万字", "world": {},
    })
    assert fields["title"] == "长篇小说"
    assert fields["genre"] == "小说/故事"
    assert fields["style"] == "故事驱动"
    assert fields["brief"] == "原本的简介"
    assert fields["scale_key"] == "长篇   约20万字"
    assert fields["world"]["characters"] == "阿甲"


def test_restore_resume_fields_rejects_invalid_metadata():
    session = {
        "title": 123, "genre": "不存在的类型", "style": ["x"],
        "brief": 42, "scale_key": "不存在的规模",
        "world": {"characters": 123, "locations": "有效地点"},
    }
    fallbacks = {
        "title": "回退书名", "genre": "科技/AI", "style": "专业严谨",
        "brief": "回退简介", "scale_key": "中篇   约10万字",
        "world": {"characters": "回退人物", "locations": "", "plot": "", "rules": "", "misc": ""},
    }
    fields = restore_resume_fields(session, fallbacks)
    assert fields["title"] == "回退书名"
    assert fields["genre"] == "科技/AI"
    assert fields["style"] == "专业严谨"
    assert fields["brief"] == "回退简介"
    assert fields["scale_key"] == "中篇   约10万字"
    assert fields["world"]["characters"] == "回退人物"
    assert fields["world"]["locations"] == "有效地点"


def test_task_session_key_is_scoped():
    assert task_session_key("同名", "t1") == "同名__task_t1"


def test_legacy_session_without_task_id_is_not_taken_over(tmp_path):
    legacy = {"title": "同名", "written_paths": ["人工章节"], "book_text": "# 人工"}
    save_session("同名", legacy, str(tmp_path))
    scoped = task_session_key("同名", "t1")
    migrate_legacy_session("同名", scoped, "t1", str(tmp_path))
    assert load_session(scoped, str(tmp_path)) == {}
    assert load_session("同名", str(tmp_path)) == legacy


def test_legacy_session_with_matching_task_id_is_migrated(tmp_path):
    legacy = {"title": "同名", "written_paths": ["定时章节"], "task_id": "t1"}
    save_session("同名", legacy, str(tmp_path))
    scoped = task_session_key("同名", "t1")
    migrate_legacy_session("同名", scoped, "t1", str(tmp_path))
    assert load_session(scoped, str(tmp_path)) == legacy
    assert load_session("同名", str(tmp_path)) == legacy