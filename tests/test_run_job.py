"""写作线程回归：空标题中止、depth=3 结局约束、定时任务续写。"""

import threading
from types import SimpleNamespace

import pytest

tkinter = pytest.importorskip("tkinter")

import lobster_book  # noqa: E402
from lobster.defaults import DEFAULT_SOUL  # noqa: E402
from lobster.sessions import (  # noqa: E402
    load_session,
    save_session,
    task_session_key,
)


class FakeApp:
    def __init__(self, **data):
        self.data = {
            "api_key": "test-key", "base_url": "https://api.deepseek.com",
            "model": "deepseek-chat", "soul": DEFAULT_SOUL, "skills": [], "world": {},
        }
        self.data.update(data)
        self._current_job = None
        self._book_text = ""

    def _ui(self, fn):
        fn()


def run_job(job):
    status = []
    done = []
    progress = []
    job.on_status = status.append
    job.on_progress = progress.append
    job.on_preview = lambda chunk, tag="": None
    job.on_done = done.append
    lobster_book.LobsterBookApp._run_job(FakeApp(), job)
    job.thread.join(5)
    assert not job.thread.is_alive()
    return status, done, progress


def test_empty_title_response_aborts_without_saving(monkeypatch):
    saved = []
    cleared = []
    monkeypatch.setattr(lobster_book, "llm_call", lambda *a, **k: "")
    monkeypatch.setattr(lobster_book, "save_book_text",
                        lambda *a, **k: saved.append(a))
    monkeypatch.setattr(lobster_book, "_clear_session", lambda *a, **k: cleared.append(a))
    job = lobster_book.WriteJob("job-empty", "空书", "个人成长", "轻松易读", "",
                                "小册子  约1万字", resume_sess={})
    status, done, progress = run_job(job)
    assert job.done is True
    assert job.success is False
    assert done == [False]
    assert saved == []
    assert cleared == []
    assert any("没有返回" in s or "生成失败" in s for s in status)


def test_depth3_ending_constraint_only_on_last_part_chapters(monkeypatch):
    prompts = []
    saved = []

    def fake_llm_call(api_key, base_url, model, messages, timeout=30, max_tokens=1024, **kwargs):
        prompt = messages[-1]["content"]
        prompts.append(prompt)
        if "请生成" in prompt and "当前位置：全书顶层" in prompt:
            return "第一部分\n第二部分\n第三部分"
        return "甲\n乙\n丙\n丁"

    def fake_llm_stream(api_key, base_url, model, messages, on_chunk,
                        on_done, on_error, stop_flag=None, **kwargs):
        on_chunk("正文")
        on_done()
        return lobster_book.STREAM_COMPLETED

    monkeypatch.setattr(lobster_book, "llm_call", fake_llm_call)
    monkeypatch.setattr(lobster_book, "llm_stream", fake_llm_stream)
    monkeypatch.setattr(lobster_book, "save_book_text",
                        lambda title, text, books_dir, suffix="": saved.append(text) or "saved.md")
    monkeypatch.setattr(lobster_book, "_save_session", lambda *a, **k: "")
    monkeypatch.setattr(lobster_book, "_clear_session", lambda *a, **k: True)
    monkeypatch.setitem(lobster_book.BOOK_SCALES, "测试巨著",
                        {"target": 1600, "depth": 3, "shape": (2, 2, 1)})

    job = lobster_book.WriteJob("job-depth3", "巨著测试", "小说/故事", "故事驱动", "",
                                "测试巨著", world={"characters": "", "locations": "",
                                                   "plot": "", "rules": "", "misc": ""},
                                resume_sess={})
    status, done, progress = run_job(job)

    assert job.success is True, status
    assert done == [True]
    assert saved and "第二部分" in saved[0]
    part_prompts = [p for p in prompts if "全书顶层" in p and "请生成" in p]
    second_part_prompts = [p for p in prompts if "当前位置：第二部分" in p and "请生成" in p]
    first_part_prompts = [p for p in prompts if "当前位置：第一部分" in p and "请生成" in p]
    assert part_prompts and all("结局章节" not in p and "总结/收尾" not in p for p in part_prompts)
    assert second_part_prompts and any("结局章节" in p for p in second_part_prompts)
    assert first_part_prompts and all("结局章节" not in p for p in first_part_prompts)


def test_resume_progress_does_not_exceed_100(monkeypatch):
    titles = [f"章节{i}" for i in range(12)]
    session = {
        "title": "续写进度", "book_text": "# 续写进度\n\n正文\n",
        "arc": "已有弧线", "written_paths": titles,
        "tree": {"__root__": titles},
    }
    monkeypatch.setattr(lobster_book, "save_book_text",
                        lambda *a, **k: "saved.md")
    monkeypatch.setattr(lobster_book, "_clear_session", lambda *a, **k: True)
    job = lobster_book.WriteJob("job-progress", "续写进度", "个人成长", "轻松易读", "",
                                "小册子  约1万字", resume_sess=session)
    status, done, progress = run_job(job)
    assert job.success is True, status
    assert done == [True]
    assert progress
    assert max(progress) <= 100
    assert progress[-1] == 100


def test_save_failure_is_not_success_and_keeps_session(monkeypatch):
    titles = [f"章节{i}" for i in range(12)]
    session = {"title": "保存失败", "book_text": "# 保存失败\n", "arc": "弧线",
               "written_paths": titles, "tree": {"__root__": titles}}
    cleared = []

    def fail_save(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(lobster_book, "save_book_text", fail_save)
    monkeypatch.setattr(lobster_book, "_clear_session", lambda *a, **k: cleared.append(a))
    job = lobster_book.WriteJob("job-save-fail", "保存失败", "个人成长", "轻松易读", "",
                                "小册子  约1万字", resume_sess=session)
    status, done, progress = run_job(job)
    assert job.done is True
    assert job.success is False
    assert done == [False]
    assert job.saved_path == ""
    assert cleared == []
    assert any("保存成书失败" in s for s in status)


class FakeWidget:
    def __init__(self):
        self.value = None

    def delete(self, *args):
        self.value = ""

    def insert(self, *args):
        self.value = args[-1]

    def set(self, value):
        self.value = value


def test_scheduled_retry_resumes_when_session_has_progress(monkeypatch):
    calls = []

    class FakeSchedulerApp:
        def __init__(self):
            self._pending_tasks = []
            self._writing = False
            self._current_job = None
            self._data_lock = threading.RLock()
            self.w_title = FakeWidget()
            self.w_genre = FakeWidget()
            self.w_style = FakeWidget()
            self.w_scale = FakeWidget()
            self.w_brief = FakeWidget()

        def _refresh_task_tree(self):
            pass

        def _show_page(self, key):
            pass

        def _save_tasks(self):
            pass

        def _start_writing(self, resume=False, scheduled=False, **kwargs):
            calls.append({"resume": resume, "scheduled": scheduled,
                          "resume_key": kwargs.get("resume_key"),
                          "scheduled_task_id": kwargs.get("scheduled_task_id")})
            self._current_job = SimpleNamespace(scheduled_task_id=None)
            return True

    monkeypatch.setattr(lobster_book, "_load_session",
                        lambda title: {"written_paths": ["第一章 > 第一节"]})
    monkeypatch.setattr(lobster_book, "migrate_legacy_session",
                        lambda title, key, task_id: key)
    task = {"id": "t1", "title": "定时书", "genre": "个人成长",
            "style": "轻松易读", "chapters": 5, "enabled": True, "status": "待机"}
    app = FakeSchedulerApp()
    lobster_book.LobsterBookApp._launch_task(app, task)
    assert calls == [{"resume": True, "scheduled": True,
                      "resume_key": "定时书__task_t1",
                      "scheduled_task_id": "t1"}]
    assert app._current_job.scheduled_task_id == "t1"


def test_scheduled_task_does_not_take_same_name_manual_session(monkeypatch, tmp_path):
    monkeypatch.setenv("LOBSTER_SESSION_DIR", str(tmp_path / "sessions"))
    manual = {"title": "同名", "written_paths": ["人工章节"],
              "book_text": "# 人工\n", "task_id": ""}
    save_session("同名", manual)
    calls = []

    class FakeSameNameApp:
        def __init__(self):
            self._pending_tasks = []
            self._writing = False
            self._current_job = None
            self._data_lock = threading.RLock()
            self.w_title = FakeWidget()
            self.w_genre = FakeWidget()
            self.w_style = FakeWidget()
            self.w_scale = FakeWidget()
            self.w_brief = FakeWidget()

        def _refresh_task_tree(self):
            pass

        def _show_page(self, key):
            pass

        def _save_tasks(self):
            pass

        def _start_writing(self, resume=False, scheduled=False, **kwargs):
            calls.append({"resume": resume, "scheduled": scheduled, **kwargs})
            self._current_job = SimpleNamespace(scheduled_task_id=None)
            return True

    task = {"id": "t1", "title": "同名", "genre": "个人成长",
            "style": "轻松易读", "chapters": 5, "enabled": True, "status": "待机"}
    app = FakeSameNameApp()
    lobster_book.LobsterBookApp._launch_task(app, task)

    assert calls and calls[0]["resume"] is False
    assert calls[0]["resume_key"] == task_session_key("同名", "t1")
    assert calls[0]["scheduled_task_id"] == "t1"
    assert load_session("同名") == manual
    assert load_session(task_session_key("同名", "t1")) == {}