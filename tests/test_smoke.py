"""GUI 模块导入冒烟测试：不创建 Tk 窗口，只做静态契约检查。"""

import inspect
import json
import os

import pytest

tkinter = pytest.importorskip("tkinter")

import lobster_book  # noqa: E402


def test_no_builtin_proxy_or_device_identity():
    assert not hasattr(lobster_book, "PROXY_BASE")
    assert not hasattr(lobster_book, "DEVICE_ID")


def test_export_dialog_accepts_explicit_title_and_text():
    sig = inspect.signature(lobster_book.LobsterBookApp._show_export_dialog)
    assert "title" in sig.parameters
    assert "book_text" in sig.parameters


def test_no_hardcoded_personal_or_commercial_defaults():
    source = inspect.getsource(lobster_book)
    assert "PLAZA_BOOKS" not in source
    dialog_source = inspect.getsource(lobster_book.LobsterBookApp._show_export_dialog)
    assert "author_name()" in dialog_source


def test_data_defaults_do_not_embed_key():
    assert lobster_book.DATA_DEFAULTS["api_key"] == ""
    assert lobster_book.DATA_DEFAULTS["base_url"].startswith("https://")


def test_stream_status_contract():
    assert lobster_book.STREAM_COMPLETED == "completed"
    assert lobster_book.STREAM_ERROR == "error"


def test_example_plaza_is_valid_json():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "plaza.example.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    assert isinstance(data["books"], list)