"""GUI 导出回归：显式 book_text 必须优先于 self._book_text（队列导出错书问题）。"""

import time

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
    yield application
    try:
        application.destroy()
    except tkinter.TclError:
        pass


def test_export_uses_explicit_book_text_not_current_page(app, monkeypatch, tmp_path):
    messages = []
    monkeypatch.setattr(lobster_book.messagebox, "showinfo",
                        lambda *a, **k: messages.append(("info", a)))
    monkeypatch.setattr(lobster_book.messagebox, "showwarning",
                        lambda *a, **k: messages.append(("warning", a)))
    monkeypatch.setattr(lobster_book.messagebox, "showerror",
                        lambda *a, **k: messages.append(("error", a)))
    out_pdf = tmp_path / "export.pdf"
    monkeypatch.setattr(lobster_book.filedialog, "asksaveasfilename",
                        lambda **kwargs: str(out_pdf))

    explicit = ("# 显式书名\n\n## 第一章\n\n显式正文内容，来自队列任务。\n\n"
                "# 第一部分\n\n## 第二章\n\n部分层级正文也不应丢失。\n")
    app._book_text = "# 旧书名\n\n## 旧章\n\n这是当前写书页的旧内容，不应导出。\n"
    app._show_export_dialog(title="显式书名", book_text=explicit)
    win = [w for w in app.winfo_children() if isinstance(w, tkinter.Toplevel)][-1]
    app._do_export(win, "显式书名", explicit, None)

    txt = tmp_path / "export.txt"
    deadline = time.time() + 5
    while time.time() < deadline and not txt.exists():
        app.update()
        time.sleep(0.02)
    app.update()

    assert txt.exists(), messages
    content = txt.read_text(encoding="utf-8")
    assert "显式正文内容" in content
    assert "部分层级正文" in content
    assert "旧内容" not in content
    # 有中文字体时应生成 PDF；没有字体时只生成 TXT 并给出 warning。
    assert out_pdf.exists() or any(kind == "warning" for kind, _ in messages)