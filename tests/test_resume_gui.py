"""GUI 续写回归：重启后必须恢复 session 中的类型/规模/简介/世界观。"""

import pytest

tkinter = pytest.importorskip("tkinter")

import lobster_book  # noqa: E402


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(lobster_book, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(lobster_book, "DATA_FILE", str(tmp_path / "lobster_data.json"))
    monkeypatch.setattr(lobster_book, "BOOKS_DIR", str(tmp_path / "books"))
    monkeypatch.setattr(lobster_book, "PLAZA_FILE", str(tmp_path / "plaza.json"))
    monkeypatch.setattr(lobster_book.LobsterBookApp, "_start_timer_worker", lambda self: None)
    try:
        application = lobster_book.LobsterBookApp()
    except tkinter.TclError as exc:
        pytest.skip(f"无图形环境：{exc}")
    application.withdraw()
    application.data["api_key"] = "test-key"
    yield application
    try:
        application.destroy()
    except tkinter.TclError:
        pass


class _StubWidget:
    """只为 _check_session 提供 get/config 的最小替身，不创建 Tk 窗口。"""

    def __init__(self, value=""):
        self.value = value
        self.state = None
        self.label = None

    def get(self):
        return self.value

    def config(self, **kwargs):
        if "state" in kwargs:
            self.state = kwargs["state"]
        if "text" in kwargs:
            self.label = kwargs["text"]


def _stub_app(title):
    app = object.__new__(lobster_book.LobsterBookApp)
    app.w_title = _StubWidget(title)
    app.w_resume_btn = _StubWidget()
    return app


def test_check_session_ignores_string_written_paths(monkeypatch):
    monkeypatch.setattr(lobster_book, "_load_session",
                        lambda title: {"written_paths": "第一章"})
    app = _stub_app("坏档")
    app._check_session()
    assert app.w_resume_btn.state == "disabled"
    assert app.w_resume_btn.label == "⟳  续写上次"


def test_check_session_enables_resume_for_list_written_paths(monkeypatch):
    monkeypatch.setattr(lobster_book, "_load_session",
                        lambda title: {"written_paths": ["第一章", "第二章"]})
    app = _stub_app("正常")
    app._check_session()
    assert app.w_resume_btn.state == "normal"
    assert "2" in app.w_resume_btn.label


def test_check_session_disabled_for_empty_written_paths(monkeypatch):
    monkeypatch.setattr(lobster_book, "_load_session",
                        lambda title: {"written_paths": []})
    app = _stub_app("空档")
    app._check_session()
    assert app.w_resume_btn.state == "disabled"


def test_resume_restores_session_metadata_and_world(app, monkeypatch):
    session = {
        "title": "长篇测试",
        "genre": "小说/故事",
        "style": "故事驱动",
        "brief": "原本的简介",
        "scale_key": "长篇   约20万字",
        "book_text": "# 长篇测试\n\n## 第一章\n\n已写正文\n",
        "written_paths": ["第一章 > 第一节"],
        "world": {"characters": "阿甲", "locations": "海边", "plot": "", "rules": "", "misc": ""},
    }
    monkeypatch.setattr(lobster_book, "_load_session", lambda title: session)
    captured = []
    monkeypatch.setattr(app, "_run_job", lambda job: captured.append(job))

    assert app._start_writing(resume=True) is True
    assert captured
    job = captured[0]
    assert job.title == "长篇测试"
    assert job.genre == "小说/故事"
    assert job.style == "故事驱动"
    assert job.brief == "原本的简介"
    assert job.scale_key == "长篇   约20万字"
    assert job.world["characters"] == "阿甲"
    assert "已写正文" in job.book_text
    assert app.w_title.get() == "长篇测试"
    assert app.w_genre.get() == "小说/故事"
    assert app.w_style.get() == "故事驱动"
    assert app.w_scale.get() == "长篇   约20万字"
    assert app.w_brief.get("1.0", "end").strip() == "原本的简介"