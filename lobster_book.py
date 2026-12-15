"""
龙虾写书 — AI 自主写书桌面应用
功能：① 自主写书 + 导出 PDF/TXT  ② 定时任务  ③ 广场阅读（演示）
"""

import datetime
import json
import logging
import os
import threading
import time
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from lobster.config import (
    DEFAULT_BASE_URL,
    ConfigError,
    author_name,
    resolve_books_dir,
    resolve_data_dir,
    resolve_plaza_file,
    validate_base_url,
    wechat_contact,
)
from lobster.db import db_available, verify_activation_code
from lobster.jobs import clearable_job_ids, stopped_job_ids
from lobster.defaults import (
    BOOK_SCALES,
    DEFAULT_SKILLS,
    DEFAULT_SOUL,
    DEFAULT_WORLD,
    GENRES,
    SCALE_KEYS,
    SKILL_CATS,
    STYLES,
    scale_key_for_chapters,
)
from lobster.exporting import (
    estimate_book_cost,
    find_cjk_font,
    markdown_to_txt,
    recommend_page_size,
    strip_md,
    toc_entries,
)
from lobster.llm import (
    STREAM_ABORTED,
    STREAM_COMPLETED,
    STREAM_ERROR,
    LLMError,
    llm_call,
    llm_stream,
)
from lobster.plaza import load_plaza_with_fallback
from lobster.prompts import (
    compose_system_prompt,
    ending_constraint,
    is_fiction_genre,
    resolve_profile,
)
from lobster.scheduler import (
    mark_finished,
    mark_started,
    new_task,
    normalize_task_fields,
    reset_stale_tasks,
    should_trigger,
)
from lobster.sessions import (
    clear_session as _clear_session,
    load_session as _load_session,
    migrate_legacy_session,
    restore_resume_fields,
    save_session as _save_session,
    session_has_progress,
    task_session_key,
)
from lobster.store import data_lock, load_data as _load_data_file
from lobster.store import save_book_text, save_data as _save_data_file

# ── PDF ──────────────────────────────────────────────────────────────────────
try:
    from fpdf import FPDF
    HAS_PDF = True
except ImportError:
    HAS_PDF = False

DATA_DIR = resolve_data_dir()
DATA_FILE = os.path.join(DATA_DIR, "lobster_data.json")
BOOKS_DIR = resolve_books_dir()
PLAZA_FILE = resolve_plaza_file()
WECHAT_CONTACT = wechat_contact()

DATA_DEFAULTS = {
    "model": "deepseek-chat",
    "tasks": [],
    "purchased": [],
    "soul": DEFAULT_SOUL,
    "skills": DEFAULT_SKILLS,
    "api_key": "",
    "base_url": DEFAULT_BASE_URL,
    "world": dict(DEFAULT_WORLD),
}


def load_data(backups=None) -> dict:
    return _load_data_file(DATA_FILE, DATA_DEFAULTS, backups=backups)


def save_data(data: dict) -> None:
    _save_data_file(data, DATA_FILE)


def db_verify_code(code: str, book_id: int) -> tuple:
    return verify_activation_code(code, book_id)


def _open_local_file(path: str) -> None:
    """跨平台打开本地文件（替代仅 Windows 可用的 os.startfile）。"""
    webbrowser.open(Path(path).resolve().as_uri())


# PDF 渲染沿用内部旧名字，逻辑在 lobster.exporting。
_strip_md = strip_md


# ── Colors ────────────────────────────────────────────────────────────────────
BG      = "#0f0f17"
PANEL   = "#1a1a2e"
CARD    = "#16213e"
ACCENT  = "#e85d4a"   # lobster red
ACCENT2 = "#f4a261"   # warm orange
FG      = "#eaeaea"
FG2     = "#8888aa"
GREEN   = "#52c41a"
BORDER  = "#2a2a4a"
MONO    = ("Consolas", 10)
SANS    = ("Segoe UI", 10)
SANS_B  = ("Segoe UI", 10, "bold")
TITLE_F = ("Segoe UI", 13, "bold")

# ── WriteJob ──────────────────────────────────────────────────────────────────

class WriteJob:
    def __init__(self, job_id, title, genre, style, brief, scale_key, world=None,
                 resume_sess=None, session_key=None, is_queue=False):
        self.job_id = job_id
        self.title = title
        self.genre = genre
        self.style = style
        self.brief = brief
        self.scale_key = scale_key
        self.world = world or {}
        resume_sess = resume_sess or {}
        self.stop_flag = threading.Event()
        self.book_text = resume_sess.get("book_text", f"# {title}\n\n")
        self.resume_sess = resume_sess
        self.session_key = session_key or title
        self.is_queue = is_queue
        self.saved_path = ""
        self.exported = False
        self.scheduled_task_id = None
        self.status = "等待中"
        self.progress = 0
        self.done = False
        self.success = False
        self.thread = None
        # Callbacks injected by caller
        self.on_status = None    # fn(msg: str)
        self.on_progress = None  # fn(pct: int)
        self.on_preview = None   # fn(chunk: str, tag: str = "")
        self.on_done = None      # fn(success: bool)

# ════════════════════════════════════════════════════════════════════
# Main App
# ════════════════════════════════════════════════════════════════════

class LobsterBookApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("龙虾写书")
        self.geometry("1100x780")
        self.minsize(900, 640)
        self.configure(bg=BG)
        self._data_lock = data_lock(DATA_FILE)
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(BOOKS_DIR, exist_ok=True)
        backups = []
        self.data = load_data(backups=backups)
        if reset_stale_tasks(self.data.get("tasks", [])):
            try:
                save_data(self.data)
            except OSError:
                pass
        self.plaza_books = load_plaza_with_fallback(PLAZA_FILE)
        self._book_text = ""
        self._writing = False
        self._timer_thread = None
        self._pending_tasks = []
        self._jobs = {}          # job_id → WriteJob (all queue jobs)
        self._current_job = None  # the interactive write-page job
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if backups:
            self.after(100, lambda p=backups[-1]: messagebox.showwarning(
                "配置文件已损坏",
                f"检测到损坏或字段非法的 lobster_data.json，已备份为：\n{p}\n"
                "可用的合法字段已写回活动配置；请检查设置。"))
        self._start_timer_worker()

    # ── Layout ───────────────────────────────────────────────────────

    def _build(self):
        self._build_header()
        self._build_nav()
        self.content = tk.Frame(self, bg=BG)
        self.content.pack(fill="both", expand=True)
        self._pages = {}
        self._build_page_write()
        self._build_page_skills()
        self._build_page_soul()
        self._build_page_tasks()
        self._build_page_plaza()
        self._build_page_queue()
        self._show_page("write")

    def _build_header(self):
        hdr = tk.Frame(self, bg=PANEL, height=56)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="🦞", font=("Segoe UI Emoji", 20),
                 bg=PANEL).pack(side="left", padx=12)
        tk.Label(hdr, text="龙虾写书", font=("Segoe UI", 17, "bold"),
                 bg=PANEL, fg=ACCENT).pack(side="left")
        tk.Label(hdr, text="AI 自主创作 · 一键出版", font=("Segoe UI", 9),
                 bg=PANEL, fg=FG2).pack(side="left", padx=12, pady=16)
        # Settings button
        tk.Button(hdr, text="⚙ 设置", font=SANS, bg=PANEL, fg=FG2,
                  activebackground=BORDER, relief="flat", cursor="hand2",
                  command=self._open_settings).pack(side="right", padx=14)

    def _build_nav(self):
        nav = tk.Frame(self, bg=CARD, height=40)
        nav.pack(fill="x")
        nav.pack_propagate(False)
        self._nav_btns = {}
        for key, label in [("write", "✍ 写书"), ("skills", "⚡ 技能"), ("soul", "✨ 灵魂"), ("tasks", "⏰ 定时任务"), ("plaza", "🏪 广场"), ("queue", "📋 队列")]:
            btn = tk.Button(nav, text=label, font=SANS_B, bg=CARD, fg=FG2,
                            activebackground=BG, relief="flat", cursor="hand2",
                            padx=20, pady=8,
                            command=lambda k=key: self._show_page(k))
            btn.pack(side="left")
            self._nav_btns[key] = btn

    def _show_page(self, key):
        for frame in self._pages.values():
            frame.pack_forget()
        if key not in self._pages:
            return
        self._pages[key].pack(fill="both", expand=True)
        for k, btn in self._nav_btns.items():
            btn.config(bg=ACCENT if k == key else CARD,
                       fg="#fff" if k == key else FG2)

    # ── Page: Write ───────────────────────────────────────────────────

    def _build_page_write(self):
        page = tk.Frame(self.content, bg=BG)
        self._pages["write"] = page

        # Left config panel
        left = tk.Frame(page, bg=PANEL, width=270)
        left.pack(side="left", fill="y", padx=(12, 6), pady=12)
        left.pack_propagate(False)

        def lbl(parent, text):
            tk.Label(parent, text=text, font=("Segoe UI", 9),
                     bg=PANEL, fg=FG2).pack(anchor="w", padx=12, pady=(10, 1))

        lbl(left, "书名")
        self.w_title = tk.Entry(left, font=SANS, bg=BG, fg=FG,
                                insertbackground=FG, relief="flat")
        self.w_title.pack(fill="x", padx=12, pady=(0, 2))
        self.w_title.insert(0, "AI时代的个人成长")

        lbl(left, "类型")
        self.w_genre = ttk.Combobox(left, font=SANS, state="readonly",
            values=GENRES)
        self.w_genre.pack(fill="x", padx=12, pady=(0, 2))
        self.w_genre.current(1)

        lbl(left, "书籍规模")
        self.w_scale = ttk.Combobox(left, font=SANS, state="readonly",
            values=SCALE_KEYS)
        self.w_scale.pack(fill="x", padx=12, pady=(0, 2))
        self.w_scale.current(0)

        self.w_cost_lbl = tk.Label(left, text="", font=("Segoe UI", 8),
                                   bg=PANEL, fg=ACCENT2)
        self.w_cost_lbl.pack(anchor="w", padx=12, pady=(0, 4))

        def _update_cost(event=None):
            key = self.w_scale.get()
            if key not in BOOK_SCALES:
                return
            est = estimate_book_cost(key)
            self.w_cost_lbl.config(
                text=(f"预计 {est['requests']} 次请求 · 输入约 {est['input_tokens'] / 1000:.0f}K"
                      f" / 输出约 {est['output_tokens'] / 1000:.0f}K tokens ·"
                      f" 参考价约 ¥{est['cost_cny']:.2f}（按 DeepSeek 价粗估）")
            )

        self.w_scale.bind("<<ComboboxSelected>>", _update_cost)
        _update_cost()

        lbl(left, "写作风格")
        self.w_style = ttk.Combobox(left, font=SANS, state="readonly",
            values=STYLES)
        self.w_style.pack(fill="x", padx=12, pady=(0, 2))
        self.w_style.current(1)

        lbl(left, "简介/大纲（可选）")
        self.w_brief = tk.Text(left, font=SANS, bg=BG, fg=FG,
                               insertbackground=FG, relief="flat",
                               height=3, wrap="word")
        self.w_brief.pack(fill="x", padx=12, pady=(0, 10))

        # Progress
        self.w_progress_var = tk.DoubleVar()
        self.w_progress = ttk.Progressbar(left, variable=self.w_progress_var,
                                          maximum=100)
        self.w_progress.pack(fill="x", padx=12, pady=(4, 2))
        self.w_status_lbl = tk.Label(left, text="待机", font=("Segoe UI", 8),
                                     bg=PANEL, fg=FG2)
        self.w_status_lbl.pack(anchor="w", padx=12)

        tk.Frame(left, bg=BORDER, height=1).pack(fill="x", padx=12, pady=10)

        self.w_start_btn = tk.Button(left, text="▶  开始写书", font=SANS_B,
                                     bg=ACCENT, fg="#fff",
                                     activebackground="#c0392b",
                                     relief="flat", cursor="hand2", pady=8,
                                     command=self._start_writing)
        self.w_start_btn.pack(fill="x", padx=12, pady=2)

        self.w_resume_btn = tk.Button(left, text="⟳  续写上次", font=SANS_B,
                                      bg="#2e7d32", fg="#fff",
                                      activebackground="#1b5e20",
                                      relief="flat", cursor="hand2", pady=8,
                                      state="disabled",
                                      command=self._resume_writing)
        self.w_resume_btn.pack(fill="x", padx=12, pady=2)

        self.w_title.bind("<KeyRelease>", self._check_session)
        self._check_session()

        self.w_stop_btn = tk.Button(left, text="⏹  停止", font=SANS_B,
                                    bg="#555", fg="#fff",
                                    activebackground="#333",
                                    relief="flat", cursor="hand2", pady=8,
                                    command=self._stop_writing, state="disabled")
        self.w_stop_btn.pack(fill="x", padx=12, pady=2)

        self.w_export_btn = tk.Button(left, text="📄  导出 PDF + TXT", font=SANS,
                                      bg=CARD, fg=FG2,
                                      activebackground=ACCENT2,
                                      relief="flat", cursor="hand2", pady=6,
                                      state="disabled",
                                      command=self._export_pdf)
        self.w_export_btn.pack(fill="x", padx=12, pady=2)

        self.w_save_draft_btn = tk.Button(left, text="💾  保存草稿 TXT", font=SANS,
                                          bg=CARD, fg=FG2,
                                          activebackground=ACCENT2,
                                          relief="flat", cursor="hand2", pady=6,
                                          command=self._save_draft_txt)
        self.w_save_draft_btn.pack(fill="x", padx=12, pady=2)

        tk.Frame(left, bg=BORDER, height=1).pack(fill="x", padx=12, pady=(8, 2))

        self.w_queue_btn = tk.Button(left, text="📋  加入队列", font=SANS_B,
                                     bg="#1a5276", fg="#fff",
                                     activebackground="#1f618d",
                                     relief="flat", cursor="hand2", padx=10, pady=8,
                                     command=self._add_to_queue)
        self.w_queue_btn.pack(fill="x", padx=12, pady=2)

        # Right: content preview
        right = tk.Frame(page, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(0, 12), pady=12)

        tk.Label(right, text="内容预览", font=("Segoe UI", 9),
                 bg=BG, fg=FG2).pack(anchor="w")
        self.w_preview = scrolledtext.ScrolledText(
            right, font=MONO, bg="#0a0a14", fg=FG,
            insertbackground=FG, relief="flat", wrap="word", state="disabled"
        )
        self.w_preview.pack(fill="both", expand=True)
        self.w_preview.tag_config("chapter", foreground=ACCENT2,
                                  font=("Segoe UI", 11, "bold"))

    # ── Thread-safe UI helpers ────────────────────────────────────────

    def _ui(self, fn):
        """Schedule fn() on the main thread (safe to call from any thread)."""
        self.after(0, fn)

    def _dialog_call(self, win, fn):
        """在对话框仍存在时把回调调回主线程。"""
        try:
            if win.winfo_exists():
                win.after(0, fn)
        except tk.TclError:
            pass

    def _set_preview(self, text):
        self.w_preview.configure(state="normal")
        self.w_preview.delete("1.0", "end")
        if text:
            self.w_preview.insert("end", text)
        self.w_preview.configure(state="disabled")

    def _preview_append(self, text, tag=None):
        self.w_preview.configure(state="normal")
        self.w_preview.insert("end", text, tag or "")
        self.w_preview.see("end")
        self.w_preview.configure(state="disabled")

    def _set_status(self, text):
        self.w_status_lbl.config(text=text)

    def _set_progress(self, val):
        self.w_progress_var.set(val)

    # ── Writing logic ─────────────────────────────────────────────────

    def _stop_writing(self):
        if self._current_job and not self._current_job.done:
            self._current_job.stop_flag.set()
            self._set_status("正在停止...")
            self.w_stop_btn.config(state="disabled")
        elif self._writing:
            self._stop_flag.set()
            self._set_status("正在停止...")
            self.w_stop_btn.config(state="disabled")

    def _resume_writing(self):
        self._start_writing(resume=True)

    def _check_session(self, event=None):
        """按当前书名刷新「续写上次」；written_paths 非列表的坏档不启用。"""
        t = self.w_title.get().strip() or "未命名书籍"
        sess = _load_session(t)
        if session_has_progress(sess):
            done = len(sess["written_paths"])
            self.w_resume_btn.config(
                state="normal",
                text=f"⟳  续写（已完成 {done} 节）")
        else:
            self.w_resume_btn.config(state="disabled", text="⟳  续写上次")

    def _on_close(self):
        active_jobs = [j for j in self._jobs.values() if not j.done]
        if self._writing or active_jobs or (self._current_job and not self._current_job.done):
            if not messagebox.askyesno(
                    "退出确认",
                    "仍有写作任务在进行。退出会停止任务，"
                    "已完成章节已保存为断点，下次可续写。\n\n确定退出？"):
                return
            if self._current_job:
                self._current_job.stop_flag.set()
            for job in active_jobs:
                job.stop_flag.set()
        self.destroy()

    def _credentials(self):
        """返回 (api_key, base_url, model)；配置不完整时返回 None 并提示。"""
        key = (self.data.get("api_key") or "").strip()
        if not key:
            messagebox.showerror(
                "未配置 API Key",
                "请设置 DEEPSEEK_API_KEY 环境变量后重启应用，"
                "或在「设置」中填入仅本次运行有效的 Key。",
            )
            return None
        try:
            base_url = validate_base_url(self.data.get("base_url") or DEFAULT_BASE_URL)
        except ConfigError as exc:
            messagebox.showerror("Base URL 配置错误", str(exc))
            return None
        return key, base_url, self.data.get("model") or "deepseek-chat"

    def _apply_resume_ui(self, fields: dict) -> None:
        self.w_title.delete(0, "end")
        self.w_title.insert(0, fields["title"])
        self.w_genre.set(fields["genre"])
        self.w_style.set(fields["style"])
        self.w_scale.set(fields["scale_key"])
        self.w_brief.delete("1.0", "end")
        self.w_brief.insert("1.0", fields["brief"])

    def _start_writing(self, resume=False, world_override=None, scheduled=False,
                       resume_key=None, scheduled_task_id=None):
        if self._current_job and not self._current_job.done:
            return False
        if self._writing:
            return False
        if self._credentials() is None:
            return False

        title      = self.w_title.get().strip() or "未命名书籍"
        genre      = self.w_genre.get()
        style      = self.w_style.get()
        brief      = self.w_brief.get("1.0", "end").strip()
        scale_key  = self.w_scale.get()
        if scale_key not in BOOK_SCALES:
            scale_key = SCALE_KEYS[0]

        sess_key = resume_key or title
        sess = _load_session(sess_key) if resume else {}
        restored = {}
        if resume and sess:
            restored = restore_resume_fields(sess, {
                "title": title, "genre": genre, "style": style,
                "brief": brief, "scale_key": scale_key,
                "world": self.data.get("world", {}),
            })
            title = restored["title"]
            genre = restored["genre"]
            style = restored["style"]
            brief = restored["brief"]
            scale_key = restored["scale_key"]
            self._apply_resume_ui(restored)

        fiction = is_fiction_genre(genre)

        # 新建小说时先弹世界构建对话框；续写/定时任务跳过。
        if fiction and not resume and world_override is None and not scheduled:
            def _after_world(world_data):
                self._start_writing(resume=False, world_override=world_data)
            self._show_world_dialog(title, genre, style, brief, _after_world)
            return True

        if world_override is not None:
            with self._data_lock:
                self.data["world"] = world_override
                try:
                    save_data(self.data)
                except OSError:
                    pass

        if fiction:
            if world_override is not None:
                world = dict(world_override)
            elif resume and restored.get("world"):
                world = dict(restored["world"])
            else:
                world = dict(self.data.get("world", {}))
        else:
            world = {}
        import uuid as _uuid
        job_id = str(_uuid.uuid4())[:8]
        job = WriteJob(job_id, title, genre, style, brief, scale_key,
                       world=world, resume_sess=sess, session_key=sess_key)
        job.scheduled_task_id = scheduled_task_id

        self._book_text = job.book_text
        self._writing = True
        self._stop_flag = job.stop_flag
        self._current_job = job

        job.on_status = self._set_status
        job.on_progress = self._set_progress
        job.on_preview = lambda chunk, tag="": self._preview_append(chunk, tag)
        job.on_done = lambda success, j=job: self._on_write_done(j, success)

        self.w_start_btn.config(state="disabled", text="写作中...")
        self.w_resume_btn.config(state="disabled")
        self.w_stop_btn.config(state="normal")
        self.w_export_btn.config(state="disabled")
        self._set_preview("")
        self._preview_append(
            f"《{title}》{'（续写）' if resume else ''}\n\n", "chapter"
        )
        if resume and sess.get("book_text"):
            self._preview_append(sess["book_text"], "chapter")

        self._run_job(job)
        return True

    def _on_write_done(self, job, success):
        """交互页任务结束回调（主线程）。"""
        self._writing = False
        self._book_text = job.book_text
        self._ui(lambda: self.w_start_btn.config(state="normal", text="▶  开始写书"))
        self._ui(lambda: self.w_stop_btn.config(state="disabled"))
        if success:
            self._ui(lambda: self.w_export_btn.config(state="normal"))
            self._ui(lambda: self.w_resume_btn.config(
                state="disabled", text="⟳  续写上次"))
        else:
            # stopped or error — allow resume
            self._ui(lambda: self.w_resume_btn.config(state="normal"))
        if job.scheduled_task_id:
            self._finish_scheduled_task(job.scheduled_task_id, success)
        self._start_next_pending()

    def _run_job(self, job: "WriteJob"):
        """Run a WriteJob in a background thread. Uses job.* for all state."""
        title     = job.title
        genre     = job.genre
        style     = job.style
        brief     = job.brief
        scale_key = job.scale_key
        scale_cfg = BOOK_SCALES.get(scale_key) or BOOK_SCALES[SCALE_KEYS[0]]
        sess      = job.resume_sess
        api_key   = (self.data.get("api_key") or "").strip()
        model     = self.data.get("model") or "deepseek-chat"
        if not api_key:
            job.done = True
            job.success = False
            self._ui(lambda: job.on_status and job.on_status(
                "未配置 API Key，请设置 DEEPSEEK_API_KEY 后重试"))
            self._ui(lambda: job.on_done and job.on_done(False))
            return
        try:
            base_url = validate_base_url(self.data.get("base_url") or DEFAULT_BASE_URL)
        except ConfigError as exc:
            job.done = True
            job.success = False
            message = str(exc)
            self._ui(lambda m=message: job.on_status and job.on_status(f"Base URL 配置错误：{m}"))
            self._ui(lambda: job.on_done and job.on_done(False))
            return

        def _worker():
            try:
                _gp = resolve_profile(genre, self.data.get("soul", DEFAULT_SOUL))
                is_fiction = _gp["is_fiction"]
                system_prompt = compose_system_prompt(
                    genre, style, brief,
                    skills=self.data.get("skills", []),
                    world=job.world if is_fiction else {},
                    user_soul=self.data.get("soul", DEFAULT_SOUL),
                )
                depth    = scale_cfg["depth"]
                shape    = scale_cfg["shape"]

                def stopped():
                    return job.stop_flag.is_set()

                def abort(msg="已停止"):
                    job.done = True
                    job.success = False
                    self._ui(lambda m=msg: job.on_status and job.on_status(m))
                    self._ui(lambda: job.on_done and job.on_done(False))

                # ── 续写状态恢复 ──────────────────────────────────
                _written_paths_restored: list = sess.get("written_paths", [])
                _written_set = set(_written_paths_restored)
                _arc_restored: str = sess.get("arc", "")
                _tree_restored: dict = sess.get("tree", {})  # parent_path → [titles]

                # ── 存档函数（每节完成后调用）────────────────────
                def _checkpoint(arc_val, written, tree_val):
                    try:
                        _save_session(job.session_key, {
                            "title": title, "genre": genre, "style": style,
                            "brief": brief, "scale_key": scale_key,
                            "world": job.world,
                            "task_id": job.scheduled_task_id or "",
                            "source": "scheduled" if job.scheduled_task_id else "interactive",
                            "arc": arc_val,
                            "book_text": job.book_text,
                            "written_paths": written,
                            "tree": tree_val,
                        })
                    except OSError as exc:
                        self._ui(lambda e=exc: job.on_status and job.on_status(
                            f"断点保存失败：{e}"))
                    # sync interactive book_text
                    if job is self._current_job:
                        self._book_text = job.book_text
                        n = len(written)
                        self._ui(lambda n=n: (
                            hasattr(self, 'w_resume_btn') and
                            self.w_resume_btn.config(
                                state="disabled",
                                text=f"⟳  续写（已完成 {n} 节）")
                        ))

                # ── 按层级分组的标题注册表 ────────────────────────
                _used_by_level = [set(), set(), set()]

                def _existing_str(level, limit=150):
                    lst = list(_used_by_level[min(level, 2)])
                    return "、".join(lst[-limit:]) if lst else ""

                def _regen_title(collided, parent_path, level):
                    """碰撞时让模型重新给一个不同的标题，失败才回退序号。"""
                    existing = _existing_str(level, 60)
                    try:
                        raw = llm_call(
                            api_key, base_url, model,
                            [{"role": "system", "content": system_prompt},
                             {"role": "user", "content":
                              f"书名：《{title}》，位置：{parent_path or '全书顶层'}\n"
                              f"标题「{collided}」已被占用，请重新给一个语义不同的替代标题。\n"
                              f"已有标题：{existing}\n"
                              f"只输出1个标题，不要编号，不要解释。"}],
                            timeout=15,
                            max_tokens=256,
                        )
                        candidate = raw.strip().split("\n")[0].strip()
                        if candidate and candidate not in _used_by_level[min(level, 2)]:
                            return candidate
                    except Exception:  # noqa: BLE001 - 标题重试失败时回退序号
                        pass
                    # 兜底：序号后缀
                    key = collided
                    counter = 2
                    while key in _used_by_level[min(level, 2)]:
                        key = f"{collided}（{counter}）"
                        counter += 1
                    return key

                def _dedup(t, level, parent_path=""):
                    bucket = _used_by_level[min(level, 2)]
                    key = t.strip()
                    if key in bucket:
                        key = _regen_title(key, parent_path, level)
                    bucket.add(key)
                    return key

                # ── 全书弧线规划（一次性，最先执行）────────────────
                def _plan_arc() -> str:
                    if is_fiction:
                        q = (
                            f"书名：《{title}》\n"
                            + (f"简介：{brief}\n" if brief else "")
                            + "请为这部小说设计一个完整、精巧的故事弧，严格包含以下四段，"
                            "每段1-2句话，不要废话：\n"
                            "【开局】主角、世界观、初始冲突是什么\n"
                            "【发展】主要冲突如何升级、出现什么转折\n"
                            "【高潮】最终决战/危机的场面\n"
                            "【结局】明确的故事结尾——胜负、代价、余韵，不允许开放式收尾\n"
                        )
                    else:
                        q = (
                            f"书名：《{title}》，类型：{genre}\n"
                            + (f"简介：{brief}\n" if brief else "")
                            + "请为这本书设计一个完整的内容弧线，严格包含以下四段，"
                            "每段1-2句话：\n"
                            "【引入】核心问题/价值主张\n"
                            "【展开】关键章节覆盖的主题序列\n"
                            "【深化】最重要的洞见或转折点\n"
                            "【收尾】如何总结升华、给读者明确的行动方向或思想落点\n"
                        )
                    try:
                        self._ui(lambda: job.on_status and job.on_status("规划全书结构弧线..."))
                        return llm_call(
                            api_key, base_url, model,
                            [{"role": "system", "content": system_prompt},
                             {"role": "user",   "content": q}],
                            timeout=30,
                            max_tokens=1200,
                        ).strip()
                    except LLMError as exc:
                        if exc.kind in ("auth", "config"):
                            raise
                        self._ui(lambda e=exc: job.on_status and job.on_status(
                            f"全书弧线规划失败（{e}），继续按章节生成"))
                        return ""

                # 续写时复用已有弧线，否则重新规划
                _arc = _arc_restored if _arc_restored else _plan_arc()

                _tree: dict = dict(_tree_restored)  # mutable copy, keyed by parent_path

                # ── 工具：同步生成子标题列表（含补充重试）────────
                def gen_children(parent_path, n, level_hint, ending=False):
                    # 续写时直接复用已存的标题，避免重新生成
                    cache_key = parent_path or "__root__"
                    if cache_key in _tree:
                        cached = _tree[cache_key]
                        if not cached:
                            raise RuntimeError("断点中没有可复用的章节标题，请重新开始")
                        for t in cached:
                            _used_by_level[min(level_hint, 2)].add(t)
                        return cached

                    level_names = ["章", "节", "小节"]
                    lname = level_names[min(level_hint, 2)]

                    def _call_once(need, exclude_extra=""):
                        existing = _existing_str(level_hint)
                        excl = "、".join([existing, exclude_extra]).strip("、") if exclude_extra else existing
                        _title_hint = _gp.get("title_hint", "")
                        ending_note = ending_constraint(is_fiction) if ending else ""
                        task_line = (
                            f"请生成{need}个{lname}标题，内容连贯，覆盖该节点应包含的主题。\n"
                            + (f"标题风格要求：{_title_hint}\n" if _title_hint else "")
                            + ending_note
                            + "每行一个标题，不要编号，不要额外说明。"
                        )
                        prompt = (
                            f"书名：《{title}》\n"
                            + (f"【全书弧线，必须遵循】\n{_arc}\n" if _arc else "")
                            + f"当前位置：{parent_path or '全书顶层'}\n"
                            + (f"本层已有标题（必须全部回避）：{excl}\n" if excl else "")
                            + task_line
                        )
                        raw = llm_call(api_key, base_url, model,
                                       [{"role": "system", "content": system_prompt},
                                        {"role": "user",   "content": prompt}],
                                       timeout=30, max_tokens=800)
                        return [line.strip() for line in raw.strip().split("\n") if line.strip()]

                    # 第一次生成
                    raw_titles = _call_once(n)[:n]

                    # 数量不足时补充重试（最多 2 轮）
                    for _ in range(2):
                        if len(raw_titles) >= n:
                            break
                        missing = n - len(raw_titles)
                        extra = _call_once(missing, exclude_extra="、".join(raw_titles))
                        raw_titles.extend(extra[:missing])

                    if not raw_titles:
                        raise RuntimeError("模型没有返回任何章节标题，已停止以保留断点")
                    titles = [_dedup(t, level_hint, parent_path) for t in raw_titles[:n]]
                    _tree[cache_key] = titles   # 存入树缓存供续写复用
                    return titles

                def _trim_head(text: str) -> str:
                    """Strip any markdown heading lines the model prepended to its content."""
                    lines = text.lstrip("\n").split("\n")
                    while lines and lines[0].lstrip().startswith("#"):
                        lines.pop(0)
                    return "\n".join(lines).lstrip("\n")

                # 小说专用：记录已写章节路径，用于前情传递
                _written_paths: list = []

                # ── 工具：流式写一个叶子节点 ──────────────────────
                def write_leaf(leaf_path, on_chunk, on_err):
                    if job.stop_flag.is_set():
                        return STREAM_ABORTED
                    arc_block = (
                        f"\n\n【全书弧线（仅供参考定位，不要复述）】\n{_arc}"
                        if _arc else ""
                    )
                    if _written_paths:
                        prev = "\n".join(f"- {p}" for p in _written_paths[-10:])
                        prev_block = (
                            f"\n\n【已写章节（按顺序，必须承接，不要重复）】\n{prev}"
                        )
                    else:
                        prev_block = ""
                    prompt = (
                        f"书名：《{title}》，当前章节：{leaf_path}\n"
                        f"请写出本节完整正文内容，约800字，直接开始叙事，不要写标题，不要写总结。"
                        + arc_block
                        + prev_block
                    )
                    status = llm_stream(api_key, base_url, model,
                               [{"role": "system", "content": system_prompt},
                                {"role": "user",   "content": prompt}],
                               on_chunk, lambda: None, on_err,
                               stop_flag=job.stop_flag)
                    return status

                # 进度从 0 开始：已写路径在循环中按“跳过”各计一次，避免续写时重复累加。
                leaf_done = [0]

                # ══════════════════════════════════════════════════
                # depth=1  root → leaves  (小册子)
                # ══════════════════════════════════════════════════
                if depth == 1:
                    n_leaves = shape[0]
                    self._ui(lambda: job.on_status and job.on_status("生成章节列表..."))
                    try:
                        leaves = gen_children("", n_leaves, 0, ending=True)
                    except Exception as e:
                        abort(f"生成失败: {e}")
                        return

                    total_leaves = len(leaves)
                    for idx, leaf in enumerate(leaves):
                        if stopped():
                            break
                        path = leaf
                        if path in _written_set:
                            leaf_done[0] += 1
                            self._ui(lambda p=int(100*leaf_done[0]/total_leaves):
                                     job.on_progress and job.on_progress(p))
                            continue
                        sep = "─" * 38
                        self._ui(lambda p=path, s=sep:
                                 job.on_preview and job.on_preview(f"\n\n{s}\n{p}\n{s}\n\n", "chapter"))
                        self._ui(lambda p=path, i=idx, t=total_leaves:
                                 job.on_status and job.on_status(f"({i+1}/{t}) 正在写「{p}」..."))
                        parts = []
                        err = [None]

                        def _c(c, st=parts):
                            st.append(c)
                            self._ui(lambda c=c: job.on_preview and job.on_preview(c))

                        status = write_leaf(path, _c, lambda e, err=err: err.__setitem__(0, e))
                        if status == STREAM_ERROR:
                            abort(f"错误: {err[0] or '生成失败'}")
                            return
                        if status != STREAM_COMPLETED or stopped():
                            break
                        _written_paths.append(path)
                        _written_set.add(path)
                        job.book_text += f"\n\n## {path}\n\n{_trim_head(''.join(parts))}"
                        if job is self._current_job:
                            self._book_text = job.book_text
                        leaf_done[0] += 1
                        _checkpoint(_arc, list(_written_paths), dict(_tree))
                        self._ui(lambda p=int(100*leaf_done[0]/total_leaves):
                                 job.on_progress and job.on_progress(p))

                # ══════════════════════════════════════════════════
                # depth=2  root → chapters → leaves  (短书/中篇/长篇)
                # ══════════════════════════════════════════════════
                elif depth == 2:
                    n_chaps, n_secs = shape
                    self._ui(lambda: job.on_status and job.on_status("生成章节大纲..."))
                    try:
                        chapters = gen_children("", n_chaps, 0, ending=True)
                    except Exception as e:
                        abort(f"生成失败: {e}")
                        return

                    total_leaves = len(chapters) * n_secs
                    total_chaps = len(chapters)

                    for ci, chap in enumerate(chapters):
                        if stopped():
                            break
                        # 如果该章所有节都已写完，跳过
                        chap_done = sum(1 for s in _tree.get(chap, [])
                                        if f"{chap} > {s}" in _written_set)
                        if chap_done == n_secs:
                            leaf_done[0] += n_secs
                            self._ui(lambda p=int(100*leaf_done[0]/total_leaves):
                                     job.on_progress and job.on_progress(p))
                            continue
                        sep = "─" * 38
                        self._ui(lambda c=chap, s=sep:
                                 job.on_preview and job.on_preview(f"\n\n{s}\n{c}\n{s}\n\n", "chapter"))
                        self._ui(lambda c=chap, i=ci, t=total_chaps:
                                 job.on_status and job.on_status(f"生成「{c}」小节标题 ({i+1}/{t})..."))
                        try:
                            sections = gen_children(chap, n_secs, 1)
                        except Exception as e:
                            abort(f"生成失败: {e}")
                            return

                        chap_header_written = any(
                            f"{chap} > " in p for p in _written_set
                        )
                        for sec in sections:
                            if stopped():
                                break
                            path = f"{chap} > {sec}"
                            if path in _written_set:
                                leaf_done[0] += 1
                                self._ui(lambda p=int(100*leaf_done[0]/total_leaves):
                                         job.on_progress and job.on_progress(p))
                                continue
                            self._ui(lambda p=path, ld=leaf_done[0], t=total_leaves:
                                     job.on_status and job.on_status(f"({ld+1}/{t}) 写「{p}」..."))
                            self._ui(lambda s=sec:
                                     job.on_preview and job.on_preview(f"\n\n### {s}\n\n", "chapter"))
                            parts = []
                            err = [None]

                            def _c(c, st=parts):
                                st.append(c)
                                self._ui(lambda c=c: job.on_preview and job.on_preview(c))

                            status = write_leaf(path, _c, lambda e, err=err: err.__setitem__(0, e))
                            if status == STREAM_ERROR:
                                abort(f"错误: {err[0] or '生成失败'}")
                                return
                            if status != STREAM_COMPLETED or stopped():
                                break
                            _written_paths.append(path)
                            _written_set.add(path)
                            content = _trim_head(''.join(parts))
                            if not chap_header_written:
                                job.book_text += f"\n\n## {chap}\n\n"
                                chap_header_written = True
                            job.book_text += f"### {sec}\n\n{content}\n\n"
                            if job is self._current_job:
                                self._book_text = job.book_text
                            leaf_done[0] += 1
                            _checkpoint(_arc, list(_written_paths), dict(_tree))
                            self._ui(lambda p=int(100*leaf_done[0]/total_leaves):
                                     job.on_progress and job.on_progress(p))

                # ══════════════════════════════════════════════════
                # depth=3  root → parts → chapters → leaves  (巨著)
                # ══════════════════════════════════════════════════
                elif depth == 3:
                    n_parts, n_chaps, n_secs = shape
                    self._ui(lambda: job.on_status and job.on_status("生成全书部分大纲..."))
                    try:
                        parts_list = gen_children("", n_parts, 0)
                    except Exception as e:
                        abort(f"生成失败: {e}")
                        return

                    total_leaves = n_parts * n_chaps * n_secs
                    total_parts = len(parts_list)

                    for pi, part in enumerate(parts_list):
                        if stopped():
                            break
                        sep2 = "═" * 38
                        self._ui(lambda p=part, s=sep2:
                                 job.on_preview and job.on_preview(f"\n\n{s}\n{p}\n{s}\n\n", "chapter"))
                        self._ui(lambda p=part, i=pi, t=total_parts:
                                 job.on_status and job.on_status(f"生成「{p}」章节大纲 ({i+1}/{t})..."))
                        try:
                            chapters = gen_children(part, n_chaps, 0,
                                               ending=(pi == total_parts - 1))
                        except Exception as e:
                            abort(f"生成失败: {e}")
                            return

                        part_header_written = any(
                            p.startswith(f"{part} > ") for p in _written_set)
                        total_chaps = len(chapters)
                        for ci, chap in enumerate(chapters):
                            if stopped():
                                break
                            sep = "─" * 38
                            self._ui(lambda c=chap, s=sep:
                                     job.on_preview and job.on_preview(f"\n\n{s}\n{c}\n{s}\n\n", "chapter"))
                            self._ui(lambda p=part, c=chap, i=ci, t=total_chaps:
                                     job.on_status and job.on_status(f"生成「{p} > {c}」小节标题 ({i+1}/{t})..."))
                            try:
                                sections = gen_children(f"{part} > {chap}", n_secs, 1)
                            except Exception as e:
                                abort(f"生成失败: {e}")
                                return

                            chap_header_written = any(
                                f"{part} > {chap} > " in p for p in _written_set
                            )
                            for sec in sections:
                                if stopped():
                                    break
                                path = f"{part} > {chap} > {sec}"
                                if path in _written_set:
                                    leaf_done[0] += 1
                                    self._ui(lambda p=int(100*leaf_done[0]/total_leaves):
                                             job.on_progress and job.on_progress(p))
                                    continue
                                self._ui(lambda p=path, ld=leaf_done[0], t=total_leaves:
                                         job.on_status and job.on_status(f"({ld+1}/{t}) 写「{p}」..."))
                                self._ui(lambda s=sec:
                                         job.on_preview and job.on_preview(f"\n\n### {s}\n\n", "chapter"))
                                sparts = []
                                err = [None]

                                def _c(c, st=sparts):
                                    st.append(c)
                                    self._ui(lambda c=c: job.on_preview and job.on_preview(c))

                                status = write_leaf(path, _c, lambda e, err=err: err.__setitem__(0, e))
                                if status == STREAM_ERROR:
                                    abort(f"错误: {err[0] or '生成失败'}")
                                    return
                                if status != STREAM_COMPLETED or stopped():
                                    break
                                _written_paths.append(path)
                                _written_set.add(path)
                                content = _trim_head(''.join(sparts))
                                if not part_header_written:
                                    job.book_text += f"\n\n# {part}\n\n"
                                    part_header_written = True
                                if not chap_header_written:
                                    job.book_text += f"## {chap}\n\n"
                                    chap_header_written = True
                                job.book_text += f"### {sec}\n\n{content}\n\n"
                                if job is self._current_job:
                                    self._book_text = job.book_text
                                leaf_done[0] += 1
                                _checkpoint(_arc, list(_written_paths), dict(_tree))
                                self._ui(lambda p=int(100*leaf_done[0]/total_leaves):
                                         job.on_progress and job.on_progress(p))

                # ── 完成 ──────────────────────────────────────────
                if leaf_done[0] == 0:
                    abort("没有写入任何章节（模型未返回标题/内容），未保存成书")
                    return
                job.done = True
                if stopped():
                    job.success = False
                    self._ui(lambda: job.on_status and job.on_status(
                        "已停止；未写完的当前节不会保存，已完成章节可续写"))
                    self._ui(lambda: job.on_done and job.on_done(False))
                else:
                    saved = ""
                    try:
                        saved = save_book_text(title, job.book_text, BOOKS_DIR, suffix=job.job_id)
                        job.saved_path = saved
                    except OSError as exc:
                        job.success = False
                        self._ui(lambda e=exc: job.on_status and job.on_status(
                            f"写作结束，但保存成书失败：{e}（断点已保留，可续写）"))
                        self._ui(lambda: job.on_done and job.on_done(False))
                        return
                    job.success = True
                    _clear_session(job.session_key)
                    self._ui(lambda p=saved: job.on_status and job.on_status(
                        f"写作完成，已保存到 {p}"))
                    self._ui(lambda: job.on_progress and job.on_progress(100))
                    self._ui(lambda: job.on_done and job.on_done(True))

            except Exception as e:
                job.done = True
                job.success = False
                self._ui(lambda e=e: job.on_status and job.on_status(f"异常: {e}，可点「续写」继续"))
                self._ui(lambda: job.on_done and job.on_done(False))

        job.thread = threading.Thread(target=_worker, daemon=True)
        job.thread.start()

    # ── Queue methods ─────────────────────────────────────────────────

    def _add_to_queue(self):
        if self._credentials() is None:
            return
        title     = self.w_title.get().strip() or "未命名书籍"
        genre     = self.w_genre.get()
        style     = self.w_style.get()
        brief     = self.w_brief.get("1.0", "end").strip()
        scale_key = self.w_scale.get()
        if scale_key not in BOOK_SCALES:
            scale_key = SCALE_KEYS[0]
        is_fiction = is_fiction_genre(genre)

        if is_fiction:
            def _after_world(world_data):
                self._submit_queue_job(title, genre, style, brief, scale_key, world=world_data)
            self._show_world_dialog(title, genre, style, brief, _after_world)
        else:
            self._submit_queue_job(title, genre, style, brief, scale_key)

    def _submit_queue_job(self, title, genre, style, brief, scale_key, world=None):
        import uuid as _uuid
        job_id = str(_uuid.uuid4())[:8]
        job = WriteJob(job_id, title, genre, style, brief, scale_key, world=world,
                       session_key=f"{title}__{job_id}", is_queue=True)
        self._jobs[job_id] = job
        self._run_queue_job(job)
        self._refresh_queue_tab()
        self._show_page("queue")

    def _run_queue_job(self, job):
        job.on_status = lambda msg: self._queue_update_row(job.job_id, status=msg)
        job.on_progress = lambda pct: self._queue_update_row(job.job_id, progress=pct)
        job.on_preview = None  # no live preview for queue jobs
        job.on_done = lambda success: self._queue_job_done(job.job_id, success)
        self._run_job(job)

    def _queue_update_row(self, job_id, status=None, progress=None):
        job = self._jobs.get(job_id)
        if not job:
            return
        if status is not None:
            job.status = status
            if hasattr(job, '_queue_status_lbl'):
                self._ui(lambda j=job, s=status:
                         hasattr(j, '_queue_status_lbl') and j._queue_status_lbl.config(text=s))
        if progress is not None:
            job.progress = progress
            if hasattr(job, '_queue_prog_var'):
                self._ui(lambda j=job, p=progress:
                         hasattr(j, '_queue_prog_var') and j._queue_prog_var.set(p))

    def _queue_job_done(self, job_id, success):
        job = self._jobs.get(job_id)
        if not job:
            return
        job.done = True
        job.success = success
        self._ui(lambda: self._refresh_queue_tab())

    def _export_queue_job(self, job):
        if not HAS_PDF:
            messagebox.showerror("错误", "PDF 导出模块未安装 (fpdf2)")
            return
        if not job.book_text.strip():
            messagebox.showinfo("提示", "任务内容为空。")
            return
        self._show_export_dialog(title=job.title, book_text=job.book_text, source_job=job)

    def _resume_queue_job(self, job):
        if not session_has_progress(_load_session(job.session_key)):
            messagebox.showinfo("无法续写", "该任务没有可用断点。")
            return
        if self._writing or (self._current_job and not self._current_job.done):
            messagebox.showinfo("正在写作", "请先让当前写作任务结束或停止。")
            return
        self._show_page("write")
        self._start_writing(resume=True, resume_key=job.session_key)

    def _clear_done_jobs(self):
        to_remove = clearable_job_ids(self._jobs)
        stopped = stopped_job_ids(self._jobs)
        if not to_remove:
            if stopped:
                messagebox.showinfo(
                    "没有可清理的成功任务",
                    "停止/失败的任务记录会保留；其断点可用于续写，避免误以为正文已保存。")
            return
        message = (f"将移除 {len(to_remove)} 个已完成任务列表记录。\n"
                   "成功任务的正文已自动保存到数据目录的 books/ 下。")
        if stopped:
            message += (f"\n\n{len(stopped)} 个停止/失败/未落盘任务会保留"
                    "（断点仍在 session 目录，可用队列「续写」恢复）。")
        if not messagebox.askyesno("清除成功任务", message):
            return
        for jid in to_remove:
            del self._jobs[jid]
        self._refresh_queue_tab()

    # ── Page: Queue ───────────────────────────────────────────────────

    def _build_page_queue(self):
        page = tk.Frame(self.content, bg=BG)
        self._pages["queue"] = page

        tk.Label(page, text="📋  并发写书队列", font=TITLE_F,
                 bg=BG, fg=FG).pack(anchor="w", padx=14, pady=(12, 4))
        tk.Label(page, text="多本书同时并发写作，后台静默生成",
                 font=SANS, bg=BG, fg=FG2).pack(anchor="w", padx=14)

        # Scrollable job list
        self.queue_list_frame = tk.Frame(page, bg=BG)
        self.queue_list_frame.pack(fill="both", expand=True, padx=12, pady=8)

        # Bottom buttons
        btn_row = tk.Frame(page, bg=BG)
        btn_row.pack(fill="x", padx=12, pady=4)
        tk.Button(btn_row, text="清除已完成", font=SANS, bg=CARD, fg=FG2,
                  relief="flat", cursor="hand2", padx=10, pady=4,
                  command=self._clear_done_jobs).pack(side="left")

        self._refresh_queue_tab()

    def _refresh_queue_tab(self):
        if not hasattr(self, 'queue_list_frame'):
            return
        for w in self.queue_list_frame.winfo_children():
            w.destroy()

        if not self._jobs:
            tk.Label(self.queue_list_frame,
                     text="暂无任务，在「写书」页面点「加入队列」",
                     font=SANS, bg=BG, fg=FG2).pack(pady=20)
            return

        for job in list(self._jobs.values()):
            self._build_queue_row(self.queue_list_frame, job)

    def _build_queue_row(self, parent, job):
        row = tk.Frame(parent, bg=CARD, pady=8)
        row.pack(fill="x", pady=4)

        # Left info
        info = tk.Frame(row, bg=CARD)
        info.pack(side="left", fill="both", expand=True, padx=12)

        title_lbl = tk.Label(info, text=f"《{job.title}》",
                             font=SANS_B, bg=CARD, fg=FG, anchor="w")
        title_lbl.pack(fill="x")

        meta_lbl = tk.Label(info,
                            text=f"{job.genre}  ·  {job.scale_key.strip()}",
                            font=SANS, bg=CARD, fg=FG2, anchor="w")
        meta_lbl.pack(fill="x")

        # Progress bar
        prog_var = tk.IntVar(value=job.progress)
        prog = ttk.Progressbar(info, variable=prog_var, maximum=100, length=300)
        prog.pack(fill="x", pady=(4, 0))

        status_lbl = tk.Label(info, text=job.status,
                              font=SANS, bg=CARD, fg=FG2, anchor="w")
        status_lbl.pack(fill="x")
        if job.saved_path:
            tk.Label(info, text=f"已保存：{job.saved_path}", font=("Segoe UI", 8),
                     bg=CARD, fg=GREEN, anchor="w").pack(fill="x")
        elif job.done and not job.saved_path:
            tk.Label(info, text="未完成：断点已保留，可后续恢复",
                     font=("Segoe UI", 8), bg=CARD, fg=ACCENT2,
                     anchor="w").pack(fill="x")

        # Store references for live updates
        job._queue_prog_var = prog_var
        job._queue_status_lbl = status_lbl

        # Right buttons
        btns = tk.Frame(row, bg=CARD)
        btns.pack(side="right", padx=12)

        stop_btn = tk.Button(btns, text="停止", font=SANS, bg=CARD, fg=FG2,
                             relief="flat", cursor="hand2", padx=8, pady=4,
                             command=lambda j=job: j.stop_flag.set())
        stop_btn.pack(pady=2)
        if job.done:
            stop_btn.config(state="disabled")

        if job.done and job.success and job.saved_path:
            export_btn = tk.Button(btns, text="导出PDF", font=SANS,
                                   bg=ACCENT, fg="#fff",
                                   relief="flat", cursor="hand2", padx=8, pady=4,
                                   command=lambda j=job: self._export_queue_job(j))
            export_btn.pack(pady=2)
        elif job.done and not job.saved_path:
            tk.Button(btns, text="续写", font=SANS, bg="#2e7d32", fg="#fff",
                      relief="flat", cursor="hand2", padx=8, pady=4,
                      command=lambda j=job: self._resume_queue_job(j)).pack(pady=2)

        job._queue_row = row

    def _save_draft_txt(self):
        text = self._book_text.strip()
        if not text:
            messagebox.showinfo("提示", "还没有内容，先开始写书吧。")
            return
        title = self.w_title.get().strip() or "未命名书籍"
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("文本文件", "*.txt")],
            initialfile=f"{title}_草稿",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            _open_local_file(path)
        except Exception as e:
            messagebox.showerror("保存失败", str(e))

    def _export_pdf(self):
        if not self._book_text.strip():
            messagebox.showinfo("提示", "书籍内容为空，请先完成写作。")
            return
        if not HAS_PDF:
            messagebox.showerror("错误", "PDF 导出模块未安装 (fpdf2)")
            return
        self._show_export_dialog(
            title=self.w_title.get().strip() or "未命名书籍",
            book_text=self._book_text,
        )

    # ── Export dialog ─────────────────────────────────────────────────

    PDF_STYLES = {
        "技术白皮书": {
            "cover_bg": (245, 247, 250), "cover_fg": (15, 25, 50),
            "accent": (0, 82, 163),      "body_bg": (255, 255, 255),
            "body_fg": (28, 32, 48),     "chapter_fg": (0, 82, 163),
        },
        "简约白": {
            "cover_bg": (255, 255, 255), "cover_fg": (20, 20, 30),
            "accent": (220, 80, 50),     "body_bg": (255, 255, 255),
            "body_fg": (30, 30, 30),     "chapter_fg": (200, 70, 40),
        },
        "商务深": {
            "cover_bg": (18, 24, 52),    "cover_fg": (240, 240, 255),
            "accent": (100, 140, 255),   "body_bg": (255, 255, 255),
            "body_fg": (20, 20, 40),     "chapter_fg": (60, 100, 200),
        },
        "暖 橙": {
            "cover_bg": (220, 80, 40),   "cover_fg": (255, 245, 235),
            "accent": (255, 200, 60),    "body_bg": (255, 255, 255),
            "body_fg": (40, 20, 10),     "chapter_fg": (200, 70, 30),
        },
        "松 绿": {
            "cover_bg": (28, 72, 58),    "cover_fg": (230, 255, 240),
            "accent": (90, 210, 140),    "body_bg": (255, 255, 255),
            "body_fg": (20, 40, 30),     "chapter_fg": (30, 130, 90),
        },
        "学术灰": {
            "cover_bg": (55, 58, 68),    "cover_fg": (240, 240, 245),
            "accent": (180, 180, 210),   "body_bg": (255, 255, 255),
            "body_fg": (30, 30, 35),     "chapter_fg": (80, 80, 110),
        },
    }

    # 页面尺寸配置
    PAGE_SIZES = {
        "A5":  {"mm": (148, 210), "body": 10, "chapter": 15, "title": 28, "desc": "短篇 · 随笔"},
        "B5":  {"mm": (176, 250), "body": 11, "chapter": 16, "title": 30, "desc": "中篇 · 推荐"},
        "A4":  {"mm": (210, 297), "body": 11, "chapter": 18, "title": 36, "desc": "长篇 · 商务"},
    }

    def _recommend_size(self, book_text: str) -> str:
        return recommend_page_size(book_text)

    def _show_export_dialog(self, title=None, book_text=None, source_job=None):
        title = title or self.w_title.get().strip() or "未命名书籍"
        if book_text is None:
            book_text = getattr(self, "_book_text", "")
        win = tk.Toplevel(self)
        win.title("导出书籍 PDF")
        win.geometry("720x820")
        win.configure(bg=BG)
        win.resizable(False, True)
        win.grab_set()

        self._export_style = tk.StringVar(value="技术白皮书")
        self._export_watermark = tk.BooleanVar(value=False)
        rec = self._recommend_size(book_text)
        self._export_size = tk.StringVar(value=rec)

        # ── Header ───────────────────────────────────────────────────
        tk.Label(win, text=f"导出《{title}》", font=("Segoe UI", 13, "bold"),
                 bg=BG, fg=FG).pack(anchor="w", padx=20, pady=(16, 4))

        # ── Style picker ──────────────────────────────────────────────
        style_frame = tk.Frame(win, bg=PANEL)
        style_frame.pack(fill="x", padx=20, pady=(0, 8))
        tk.Label(style_frame, text="封面风格", font=SANS_B,
                 bg=PANEL, fg=FG2).pack(anchor="w", padx=12, pady=(8, 4))
        btn_row = tk.Frame(style_frame, bg=PANEL)
        btn_row.pack(anchor="w", padx=12, pady=(0, 10))
        self._style_btns = {}
        for name, st in self.PDF_STYLES.items():
            bg_hex = "#{:02x}{:02x}{:02x}".format(*st["cover_bg"])
            fg_hex = "#{:02x}{:02x}{:02x}".format(*st["cover_fg"])
            ac_hex = "#{:02x}{:02x}{:02x}".format(*st["accent"])
            label = name if name != "技术白皮书" else "技术白皮书 ★"
            btn = tk.Button(btn_row, text=label, font=("Segoe UI", 9, "bold"),
                            bg=bg_hex, fg=fg_hex,
                            activebackground=ac_hex, activeforeground=fg_hex,
                            relief="flat", cursor="hand2", padx=14, pady=8,
                            command=lambda n=name: self._select_style(n))
            btn.pack(side="left", padx=3)
            self._style_btns[name] = btn
        tk.Label(style_frame, text="★ 技术白皮书 为推荐风格，适合知识类、AI 类书籍正式发布",
                 font=("Segoe UI", 8), bg=PANEL, fg=GREEN).pack(anchor="w", padx=12, pady=(0, 6))
        self._select_style("技术白皮书")

        # ── Page size picker ──────────────────────────────────────────
        size_frame = tk.Frame(win, bg=PANEL)
        size_frame.pack(fill="x", padx=20, pady=(0, 8))
        hdr_row = tk.Frame(size_frame, bg=PANEL)
        hdr_row.pack(fill="x", padx=12, pady=(8, 4))
        tk.Label(hdr_row, text="页面尺寸", font=SANS_B, bg=PANEL, fg=FG2).pack(side="left")
        tk.Label(hdr_row, text=f"推荐：{rec}", font=("Segoe UI", 9),
                 bg=PANEL, fg=GREEN).pack(side="left", padx=8)
        size_btn_row = tk.Frame(size_frame, bg=PANEL)
        size_btn_row.pack(anchor="w", padx=12, pady=(0, 10))
        self._size_btns = {}
        for sname, scfg in self.PAGE_SIZES.items():
            w_mm, h_mm = scfg["mm"]
            label_text = f"{sname}\n{w_mm}×{h_mm}mm\n{scfg['desc']}"
            is_rec = (sname == rec)
            btn = tk.Button(size_btn_row, text=label_text,
                            font=("Segoe UI", 8), justify="center",
                            bg=CARD if not is_rec else "#1e3a1e",
                            fg=GREEN if is_rec else FG2,
                            activebackground=PANEL,
                            relief="solid" if is_rec else "flat",
                            bd=1 if is_rec else 0,
                            cursor="hand2", padx=14, pady=8,
                            command=lambda n=sname: self._select_size(n))
            btn.pack(side="left", padx=3)
            self._size_btns[sname] = btn

        # ── Book info ─────────────────────────────────────────────────
        info_frame = tk.Frame(win, bg=PANEL)
        info_frame.pack(fill="x", padx=20, pady=(0, 8))

        def info_row(parent, label, default="", show=None):
            row = tk.Frame(parent, bg=PANEL)
            row.pack(fill="x", padx=12, pady=3)
            tk.Label(row, text=label, font=SANS, bg=PANEL, fg=FG2,
                     width=6, anchor="e").pack(side="left", padx=(0, 8))
            e = tk.Entry(row, font=SANS, bg=BG, fg=FG, insertbackground=FG,
                         relief="flat", show=show)
            e.pack(side="left", fill="x", expand=True, ipady=4)
            e.insert(0, default)
            return e

        tk.Label(info_frame, text="书籍信息", font=SANS_B,
                 bg=PANEL, fg=FG2).pack(anchor="w", padx=12, pady=(8, 2))
        self.exp_author   = info_row(info_frame, "作者", author_name())
        self.exp_subtitle = info_row(info_frame, "副标题", "")
        tk.Frame(info_frame, bg=BG, height=6).pack()

        # ── Preface + Postscript ──────────────────────────────────────
        mid = tk.Frame(win, bg=BG)
        mid.pack(fill="both", expand=True, padx=20, pady=(0, 8))
        mid.columnconfigure(0, weight=1)
        mid.columnconfigure(1, weight=1)

        def section(parent, col, label, attr):
            f = tk.Frame(parent, bg=PANEL)
            f.grid(row=0, column=col, sticky="nsew", padx=(0 if col else 0, 6 if col==0 else 0))
            hdr = tk.Frame(f, bg=PANEL)
            hdr.pack(fill="x", padx=10, pady=(8, 2))
            tk.Label(hdr, text=label, font=SANS_B, bg=PANEL, fg=FG2).pack(side="left")
            txt = tk.Text(f, font=("Segoe UI", 9), bg=BG, fg=FG,
                          insertbackground=FG, relief="flat", wrap="word", height=7)
            txt.insert("1.0", "")
            txt.pack(fill="both", expand=True, padx=10, pady=(0, 10))
            tk.Button(hdr, text="AI 生成", font=("Segoe UI", 8),
                      bg=ACCENT, fg="#fff", activebackground="#c0392b",
                      relief="flat", cursor="hand2", padx=6, pady=2,
                      command=lambda a=attr, lbl=label, t=txt: self._ai_gen_section(a, lbl, title, t)
                      ).pack(side="right")
            setattr(self, attr, txt)

        section(mid, 0, "前  言", "exp_preface")
        section(mid, 1, "后  记", "exp_postscript")
        tk.Label(mid, text="前言/后记默认留空；点击「AI 生成」才会请求模型并消耗 token。",
                 font=("Segoe UI", 8), bg=BG, fg=FG2).grid(
                     row=1, column=0, columnspan=2, sticky="w", padx=4, pady=(4, 0))

        # ── Watermark ─────────────────────────────────────────────────
        wm_frame = tk.Frame(win, bg=PANEL)
        wm_frame.pack(fill="x", padx=20, pady=(0, 8))
        wm_inner = tk.Frame(wm_frame, bg=PANEL)
        wm_inner.pack(fill="x", padx=12, pady=8)
        tk.Checkbutton(wm_inner, text="添加「AI 生成」水印",
                       variable=self._export_watermark,
                       font=SANS_B, bg=PANEL, fg=FG,
                       activebackground=PANEL, activeforeground=FG,
                       selectcolor=BG, cursor="hand2").pack(side="left")
        tk.Label(wm_inner, text="  每页对角线淡灰色文字，标注 AI 创作来源",
                 font=("Segoe UI", 8), bg=PANEL, fg=FG2).pack(side="left")

        # ── Buttons ───────────────────────────────────────────────────
        btn_bar = tk.Frame(win, bg=BG)
        btn_bar.pack(fill="x", padx=20, pady=(0, 14))
        tk.Button(btn_bar, text="取消", font=SANS, bg=CARD, fg=FG2,
                  relief="flat", cursor="hand2", padx=16, pady=6,
                  command=win.destroy).pack(side="right", padx=4)
        tk.Button(btn_bar, text="📄  导出 PDF + TXT", font=SANS_B,
                  bg=ACCENT, fg="#fff", activebackground="#c0392b",
                  relief="flat", cursor="hand2", padx=20, pady=6,
                  command=lambda: self._do_export(win, title, book_text, source_job)).pack(side="right")

    def _select_style(self, name):
        self._export_style.set(name)
        for n, btn in self._style_btns.items():
            if n == name:
                btn.config(relief="solid", bd=2)
            else:
                btn.config(relief="flat", bd=0)

    def _select_size(self, name):
        self._export_size.set(name)
        for n, btn in self._size_btns.items():
            if n == name:
                btn.config(bg="#1e3a1e", fg=GREEN, relief="solid", bd=1)
            else:
                btn.config(bg=CARD, fg=FG2, relief="flat", bd=0)

    def _ai_gen_section(self, attr, label, title, widget=None):
        widget = widget if widget is not None else getattr(self, attr, None)
        if widget is None:
            return
        creds = self._credentials()
        if creds is None:
            return
        api_key, base_url, model = creds

        def _update(text):
            try:
                if not widget.winfo_exists():
                    return
                widget.delete("1.0", "end")
                widget.insert("1.0", text)
            except tk.TclError:
                return

        widget.delete("1.0", "end")
        widget.insert("1.0", "AI生成中…")

        is_preface = "前" in label
        prompt = (
            f"为书籍《{title}》写一段{'前言' if is_preface else '后记'}，"
            f"约200字，{'介绍本书的写作背景、目的和读者收益' if is_preface else '总结写作感悟、致谢和展望'}，"
            "语言真诚自然，不要太正式。"
            "只输出正文内容，不要使用任何Markdown格式（不要**加粗**、不要#标题、不要-列表），纯文字段落即可。"
        )

        def gen():
            try:
                text = llm_call(api_key, base_url, model,
                                [{"role": "user", "content": prompt}],
                                timeout=30, max_tokens=600)
                self.after(0, lambda t=text: _update(t))
            except LLMError as exc:
                self.after(0, lambda e=exc: _update(f"生成失败: {e}"))
            except Exception as exc:  # noqa: BLE001 - 后台线程兜底
                self.after(0, lambda e=exc: _update(f"生成失败: {e}"))
        threading.Thread(target=gen, daemon=True).start()

    def _do_export(self, win, title, book_text=None, source_job=None):
        # 用户选一个基础路径（不含扩展名），同时生成 .pdf 和 .txt
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF 文件", "*.pdf")],
            initialfile=title,
            parent=win,
        )
        if not path:
            return
        # 统一去掉扩展名，分别拼 .pdf / .txt
        base = path[:-4] if path.lower().endswith(".pdf") else path
        path_pdf = base + ".pdf"
        path_txt = base + ".txt"

        style_name = self._export_style.get()
        st = self.PDF_STYLES[style_name]
        author     = self.exp_author.get().strip() or "龙虾写书"
        subtitle   = self.exp_subtitle.get().strip()
        preface    = self.exp_preface.get("1.0", "end").strip()
        postscript = self.exp_postscript.get("1.0", "end").strip()
        book_text  = book_text or ""
        use_wm     = self._export_watermark.get()

        size_name = self._export_size.get()
        size_cfg  = self.PAGE_SIZES[size_name]
        win.destroy()

        def build():
            try:
                # 先写 TXT，保证 PDF 字体/渲染失败时至少保留纯文本。
                txt_content = markdown_to_txt(book_text, title, author, subtitle,
                                              preface, postscript)
                with open(path_txt, "w", encoding="utf-8") as f:
                    f.write(txt_content)
                if source_job is not None:
                    source_job.exported = True

                # ── 加载中文字体（仓库 assets 或系统字体）──────────────
                font_path = find_cjk_font()
                if not font_path:
                    # 没有中文字体时不生成损坏的 PDF，只导出 TXT。
                    self.after(0, lambda: messagebox.showwarning(
                        "仅导出 TXT",
                        "未找到中文字体，无法生成 PDF。\n"
                        "TXT 已保存；如需 PDF，请安装中文字体或放置 "
                        "assets/fonts/NotoSansSC-Regular.otf。"))
                    return

                W, H = size_cfg["mm"]
                sz_body    = size_cfg["body"]
                sz_chapter = size_cfg["chapter"]
                sz_title   = size_cfg["title"]
                margin     = max(16, int(W * 0.10))

                wm_text = "AI 生成" if use_wm else ""

                class _PDF(FPDF):
                    def header(self_pdf):
                        if not wm_text:
                            return
                        with self_pdf.local_context():
                            self_pdf.set_font(fn, size=44)
                            self_pdf.set_text_color(218, 220, 225)
                            tw = self_pdf.get_string_width(wm_text)
                            with self_pdf.rotation(40, x=W / 2, y=H / 2):
                                self_pdf.text(W / 2 - tw / 2, H / 2, wm_text)

                pdf = _PDF(orientation="P", unit="mm", format=(W, H))
                pdf.add_font("CN", "", font_path)
                fn = "CN"

                mx = margin  # left/right margin shorthand
                # Sync fpdf2's internal margins so auto-break / multi_cell continuation
                # uses the same horizontal position as our manual set_x(mx) calls.
                pdf.set_margins(mx, mx, mx)
                pdf.set_auto_page_break(auto=True, margin=margin)

                # ── 封面 ──────────────────────────────────────────────
                pdf.add_page()
                cbg = st["cover_bg"]
                pdf.set_fill_color(*cbg)
                pdf.rect(0, 0, W, H, "F")

                ac = st["accent"]
                pdf.set_fill_color(*ac)
                pdf.rect(0, 0, 10, H, "F")

                cfg = st["cover_fg"]
                pdf.set_text_color(*cfg)
                pdf.set_font(fn, size=sz_title)
                pdf.set_xy(mx, H * 0.28)
                pdf.multi_cell(W - mx - 10, sz_title * 0.45, title, align="L")

                if subtitle:
                    pdf.set_font(fn, size=sz_body + 2)
                    pdf.set_text_color(*ac)
                    pdf.set_x(mx)
                    pdf.cell(0, 9, subtitle, new_x="LMARGIN", new_y="NEXT")

                pdf.set_draw_color(*ac)
                pdf.set_line_width(0.6)
                y_line = pdf.get_y() + 5
                pdf.line(mx, y_line, W - mx, y_line)

                pdf.set_font(fn, size=sz_body + 1)
                pdf.set_text_color(*cfg)
                pdf.set_xy(mx, y_line + 7)
                pdf.cell(0, 7, f"作者：{author}", new_x="LMARGIN", new_y="NEXT")

                # ── 前言 ──────────────────────────────────────────────
                if preface:
                    pdf.add_page()
                    _chapter_header(pdf, fn, st, W, "前  言", sz_chapter)
                    pdf.set_font(fn, size=sz_body)
                    pdf.set_text_color(*st["body_fg"])
                    pdf.set_x(mx)
                    lh = sz_body * 0.65
                    pdf.multi_cell(W - mx * 2, lh, _strip_md(preface))

                # ── 目录 ──────────────────────────────────────────────
                toc = toc_entries(book_text, title)
                if toc:
                    pdf.add_page()
                    _chapter_header(pdf, fn, st, W, "目  录", sz_chapter)
                    pdf.set_font(fn, size=sz_body)
                    pdf.set_text_color(*st["body_fg"])
                    for i, (level, name) in enumerate(toc, 1):
                        prefix = "    " if level == 2 else ""
                        pdf.set_x(mx)
                        pdf.cell(W - mx * 2, sz_body * 0.75, f"{i}.  {prefix}{name}",
                                 new_x="LMARGIN", new_y="NEXT")

                # ── 正文各章 ──────────────────────────────────────────
                import re as _re
                lines = book_text.split("\n")
                skip_outline = False
                title_skipped = False
                _last_was_blank = False   # deduplicate blank lines
                _page_break_trigger = H - margin
                lh = sz_body * 0.65

                for line in lines:
                    if line.startswith("# "):
                        name = line[2:].strip()
                        if not title_skipped:
                            title_skipped = True
                            if not name or name == title:
                                continue
                        _last_was_blank = False
                        pdf.add_page()
                        _chapter_header(pdf, fn, st, W, name, sz_chapter + 2)
                        continue
                    if line.startswith("## 大纲"):
                        skip_outline = True
                        continue
                    if skip_outline and line.startswith("## "):
                        skip_outline = False
                    if skip_outline:
                        continue

                    if line.startswith("## "):
                        _last_was_blank = False
                        pdf.add_page()
                        _chapter_header(pdf, fn, st, W, line[3:].strip())

                    elif line.startswith("### "):
                        _last_was_blank = False
                        # Keep the sub-heading with at least 2 body lines below it;
                        # if there isn't room, start a fresh page instead.
                        needed = sz_body * 0.8 + 1 + lh * 2
                        if pdf.get_y() + needed > _page_break_trigger:
                            pdf.add_page()
                        pdf.set_font(fn, size=sz_body + 2)
                        pdf.set_text_color(*st["accent"])
                        pdf.set_x(mx)
                        pdf.cell(0, sz_body * 0.8, _strip_md(line[4:].strip()), new_x="LMARGIN", new_y="NEXT")
                        pdf.ln(1)

                    elif line.startswith("#### "):
                        _last_was_blank = False
                        pdf.set_font(fn, size=sz_body + 1)
                        pdf.set_text_color(*st["body_fg"])
                        pdf.set_x(mx)
                        pdf.cell(0, sz_body * 0.75, _strip_md(line[5:].strip()), new_x="LMARGIN", new_y="NEXT")

                    else:
                        bullet_m  = _re.match(r'^(\s*)[-*+]\s+(.*)', line)
                        ordered_m = _re.match(r'^(\s*)(\d+)\.\s+(.*)', line)
                        pdf.set_font(fn, size=sz_body)
                        pdf.set_text_color(*st["body_fg"])
                        if bullet_m:
                            _last_was_blank = False
                            ind = len(bullet_m.group(1)) * 3
                            pdf.set_x(mx + ind)
                            pdf.multi_cell(W - mx * 2 - ind, lh, "- " + _strip_md(bullet_m.group(2)))
                        elif ordered_m:
                            _last_was_blank = False
                            ind = len(ordered_m.group(1)) * 3
                            pdf.set_x(mx + ind)
                            pdf.multi_cell(W - mx * 2 - ind, lh,
                                           f"{ordered_m.group(2)}. {_strip_md(ordered_m.group(3))}")
                        elif line.strip():
                            _last_was_blank = False
                            pdf.set_x(mx)
                            pdf.multi_cell(W - mx * 2, lh, _strip_md(line.strip()))
                        else:
                            # Blank line: add small gap only once per run of blanks,
                            # and only when not near the bottom (avoids auto-break
                            # creating an empty page before the next add_page()).
                            if not _last_was_blank and pdf.get_y() + lh * 2 < _page_break_trigger:
                                pdf.ln(lh)
                            _last_was_blank = True
                            continue

                    _last_was_blank = False

                # ── 后记 ──────────────────────────────────────────────
                if postscript:
                    pdf.add_page()
                    _chapter_header(pdf, fn, st, W, "后  记", sz_chapter)
                    pdf.set_font(fn, size=sz_body)
                    pdf.set_text_color(*st["body_fg"])
                    pdf.set_x(mx)
                    pdf.multi_cell(W - mx * 2, sz_body * 0.65, _strip_md(postscript))

                pdf.output(path_pdf)

                self.after(0, lambda: messagebox.showinfo(
                    "导出成功",
                    f"已同时生成两个文件：\n\nPDF：{path_pdf}\n\nTXT：{path_txt}"
                ))
            except Exception as e:
                extra = f"\n\nTXT 已保存：{path_txt}" if os.path.exists(path_txt) else ""
                self.after(0, lambda e=e, x=extra: messagebox.showerror(
                    "导出失败", f"{e}{x}"))

        threading.Thread(target=build, daemon=True).start()


    # ── World Builder Dialog ─────────────────────────────────────────────────
    def _show_world_dialog(self, title, genre, style, brief, on_confirm):
        """弹出世界构建对话框：AI 生成 → 用户查看/编辑 → 确认后回调 on_confirm(world_dict)。"""
        creds = self._credentials()
        if creds is None:
            return
        api_key, base_url, model = creds

        win = tk.Toplevel(self)
        win.title(f"世界构建 — 《{title}》")
        win.geometry("820x680")
        win.configure(bg=BG)
        win.resizable(True, True)
        win.grab_set()

        # ── 标题栏 ──────────────────────────────────────────────────
        hdr = tk.Frame(win, bg=PANEL, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="🌍  世界构建", font=("Segoe UI", 13, "bold"),
                 bg=PANEL, fg=FG).pack(side="left", padx=20)
        status_lbl = tk.Label(hdr, text="AI 生成中...", font=("Segoe UI", 9),
                              bg=PANEL, fg=ACCENT2)
        status_lbl.pack(side="left", padx=6)

        regen_btn = tk.Button(hdr, text="重新生成", font=SANS, bg=CARD, fg=FG2,
                              relief="flat", cursor="hand2", padx=10, pady=3,
                              state="disabled")
        regen_btn.pack(side="right", padx=8)
        tk.Frame(win, bg=BORDER, height=1).pack(fill="x")

        # ── 滚动主区域 ──────────────────────────────────────────────
        canvas = tk.Canvas(win, bg=BG, highlightthickness=0)
        vsb = ttk.Scrollbar(win, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=BG)
        cw = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(cw, width=e.width))
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        def _wheel(event):
            if not canvas.winfo_exists():
                return
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind("<MouseWheel>", _wheel)
        canvas.bind("<Enter>", lambda e: canvas.focus_set())

        SECTIONS = [
            ("characters", "👤 人物档案",         6),
            ("locations",  "📍 场所设定",          4),
            ("plot",       "📖 核心情节/任务线",   5),
            ("rules",      "⚖  世界规则/逻辑约束", 4),
            ("misc",       "📝 其他备注",          3),
        ]
        txt_widgets = {}
        for key, label, h in SECTIONS:
            card = tk.Frame(inner, bg=CARD,
                            highlightbackground=BORDER, highlightthickness=1)
            card.pack(fill="x", padx=16, pady=(10, 0))
            tk.Label(card, text=label, font=SANS_B, bg=CARD, fg=FG
                     ).pack(anchor="w", padx=12, pady=(8, 3))
            txt = tk.Text(card, font=MONO, bg=BG, fg=FG,
                          insertbackground=FG, relief="flat",
                          height=h, wrap="word", padx=8, pady=6)
            txt.pack(fill="x", padx=12, pady=(0, 10))
            txt_widgets[key] = txt
        tk.Frame(inner, bg=BG, height=6).pack()

        # ── 底部按钮行 ───────────────────────────────────────────────
        btn_bar = tk.Frame(win, bg=PANEL, pady=10)
        btn_bar.pack(fill="x", side="bottom")
        tk.Frame(win, bg=BORDER, height=1).pack(fill="x", side="bottom")

        def _confirm():
            world = {k: txt_widgets[k].get("1.0", "end-1c").strip()
                     for k in txt_widgets}
            with self._data_lock:
                self.data["world"] = world
                try:
                    save_data(self.data)
                except OSError:
                    pass
            win.destroy()
            on_confirm(world)

        def _cancel():
            win.destroy()

        tk.Button(btn_bar, text="✕  取消", font=SANS, bg=CARD, fg=FG2,
                  relief="flat", cursor="hand2", padx=16, pady=6,
                  command=_cancel).pack(side="right", padx=8)
        confirm_btn = tk.Button(btn_bar, text="✔  确认，开始写书", font=SANS_B,
                                bg=ACCENT, fg="#fff", activebackground="#c0392b",
                                relief="flat", cursor="hand2", padx=16, pady=6,
                                state="disabled", command=_confirm)
        confirm_btn.pack(side="right", padx=4)

        # ── AI 生成世界设定 ──────────────────────────────────────────
        def _parse_world(raw: str) -> dict:
            import re
            tags = {"characters": "", "locations": "", "plot": "", "rules": "", "misc": ""}
            tag_map = {
                "人物": "characters", "角色": "characters",
                "场所": "locations",  "地点": "locations",
                "情节": "plot",       "任务": "plot",
                "规则": "rules",      "逻辑": "rules", "世界": "rules",
                "备注": "misc",       "其他": "misc",
            }
            cur_key = None
            buf = []
            for line in raw.split("\n"):
                m = re.match(r"^[【\[＜<]([^】\]＞>]+)[】\]＞>]", line.strip())
                if m:
                    if cur_key and buf:
                        tags[cur_key] = "\n".join(buf).strip()
                        buf = []
                    label = m.group(1)
                    cur_key = next((v for k, v in tag_map.items() if k in label), None)
                elif cur_key and line.strip():
                    buf.append(line.rstrip())
            if cur_key and buf:
                tags[cur_key] = "\n".join(buf).strip()
            return tags

        def _fill_widgets(world: dict):
            for key, txt in txt_widgets.items():
                txt.delete("1.0", "end")
                txt.insert("1.0", world.get(key, ""))
            status_lbl.config(text="生成完成，可直接编辑后确认", fg="#4caf50")
            regen_btn.config(state="normal")
            confirm_btn.config(state="normal")

        def _generate():
            prompt = (
                f"书名：《{title}》\n"
                f"类型：{genre}，风格：{style}\n"
                + (f"简介/方向：{brief}\n" if brief else "")
                + "\n请为这部小说生成详细的世界构建资料，严格按以下格式输出，"
                "每个标签占独立一行，内容在标签下方：\n\n"
                "【人物档案】\n（每行：姓名 | 性格/背景/能力/目标，至少3个主要人物）\n\n"
                "【场所设定】\n（每行：地名 | 特征/氛围/用途，至少3个重要场所）\n\n"
                "【核心情节/任务线】\n（分阶段描述主线与重要转折，约150字）\n\n"
                "【世界规则/逻辑约束】\n（列出这个世界特有的规则、能力体系、物理法则，每行一条）\n\n"
                "【其他备注】\n（写作风格建议、特定梗、禁忌等）"
            )
            try:
                raw = llm_call(
                    api_key, base_url, model,
                    [{"role": "system",
                      "content": "你是一位经验丰富的小说策划编辑，擅长构建完整、自洽的故事世界观。"},
                     {"role": "user", "content": prompt}],
                    timeout=40, max_tokens=1800,
                )
                world = _parse_world(raw)
                self._dialog_call(win, lambda: _fill_widgets(world))
            except Exception as e:
                message = f"生成失败: {e}，请手动填写后确认"
                self._dialog_call(win, lambda m=message: status_lbl.config(text=m, fg=ACCENT))
                self._dialog_call(win, lambda: confirm_btn.config(state="normal"))
                self._dialog_call(win, lambda: regen_btn.config(state="normal"))

        def _start_gen():
            status_lbl.config(text="AI 生成中...", fg=ACCENT2)
            regen_btn.config(state="disabled")
            confirm_btn.config(state="disabled")
            for txt in txt_widgets.values():
                txt.delete("1.0", "end")
            threading.Thread(target=_generate, daemon=True).start()

        regen_btn.config(command=_start_gen)

        # 已有存档则直接填入，否则自动生成
        saved_world = self.data.get("world", {})
        if any(saved_world.get(k, "").strip() for k in txt_widgets):
            _fill_widgets(saved_world)
            status_lbl.config(text="已加载上次设定，可编辑后确认", fg="#4caf50")
        else:
            threading.Thread(target=_generate, daemon=True).start()

    # ── Page: Tasks ───────────────────────────────────────────────────────────
    def _build_page_tasks(self):
        page = tk.Frame(self.content, bg=BG)
        self._pages["tasks"] = page

        # Input area
        top = tk.Frame(page, bg=PANEL)
        top.pack(fill="x", padx=12, pady=12)

        tk.Label(top, text="⏰  定时写书任务", font=TITLE_F,
                 bg=PANEL, fg=FG).pack(anchor="w", padx=14, pady=(12, 4))
        tk.Label(top, text="用一句话描述任务，AI 自动解析",
                 font=SANS, bg=PANEL, fg=FG2).pack(anchor="w", padx=14)

        input_row = tk.Frame(top, bg=PANEL)
        input_row.pack(fill="x", padx=14, pady=(8, 12))

        self.t_nlp = tk.Entry(input_row, font=("Segoe UI", 11), bg=BG, fg=FG,
                              insertbackground=FG, relief="flat")
        self.t_nlp.pack(side="left", fill="x", expand=True, ipady=6)
        self.t_nlp.insert(0, "每天早上8点写一本关于AI创业的书，5章，轻松风格")
        self.t_nlp.bind("<Return>", lambda e: self._parse_task())

        self.t_parse_btn = tk.Button(input_row, text="AI 解析 →", font=SANS_B,
                                     bg=ACCENT, fg="#fff",
                                     activebackground="#c0392b",
                                     relief="flat", cursor="hand2", padx=14, pady=6,
                                     command=self._parse_task)
        self.t_parse_btn.pack(side="left", padx=(8, 0))

        # Parsed result confirmation card
        self.t_confirm_frame = tk.Frame(page, bg=CARD)
        # (packed on demand)

        # Task list
        tk.Label(page, text="任务列表", font=("Segoe UI", 9),
                 bg=BG, fg=FG2).pack(anchor="w", padx=14, pady=(4, 2))

        list_frame = tk.Frame(page, bg=BG)
        list_frame.pack(fill="both", expand=True, padx=12, pady=(0, 4))

        cols = ("描述", "时间", "重复", "章节", "风格", "状态")
        self.task_tree = ttk.Treeview(list_frame, columns=cols,
                                      show="headings", height=10)
        widths = [220, 70, 80, 50, 90, 70]
        for col, w in zip(cols, widths):
            self.task_tree.heading(col, text=col)
            self.task_tree.column(col, width=w)
        self.task_tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(list_frame, orient="vertical",
                           command=self.task_tree.yview)
        sb.pack(side="right", fill="y")
        self.task_tree.configure(yscrollcommand=sb.set)

        tk.Button(page, text="🗑  删除选中", font=SANS, bg=CARD, fg=FG2,
                  activebackground=ACCENT, activeforeground="#fff",
                  relief="flat", cursor="hand2", padx=10, pady=4,
                  command=self._delete_task).pack(anchor="w", padx=12, pady=(0, 8))

        self._refresh_task_tree()

    def _parse_task(self):
        text = self.t_nlp.get().strip()
        if not text:
            return
        creds = self._credentials()
        if creds is None:
            return
        api_key, base_url, model = creds
        self.t_parse_btn.config(state="disabled", text="解析中...")

        def do_parse():
            parse_prompt = (
                "从用户描述中提取写书任务信息，只输出 JSON，不要解释，格式：\n"
                '{"title":"书名/主题","genre":"商业/管理|个人成长|科技/AI|小说/故事|知识科普|投资理财",'
                '"chapters":章节数整数,"style":"专业严谨|轻松易读|故事驱动|数据导向|励志激励",'
                '"time":"HH:MM","repeat":"每天|每周一|每周二|每周三|每周四|每周五|每周六|每周日|仅一次"}\n\n'
                f'用户描述：{text}'
            )
            try:
                raw = llm_call(api_key, base_url, model,
                               [{"role": "user", "content": parse_prompt}],
                               timeout=30, max_tokens=500)
                start = raw.find("{")
                end   = raw.rfind("}") + 1
                parsed = json.loads(raw[start:end])
                self.after(0, lambda p=parsed: self._show_task_confirm(p))
            except LLMError as exc:
                self.after(0, lambda e=exc: messagebox.showerror("解析失败", str(e)))
            except (ValueError, json.JSONDecodeError) as exc:
                self.after(0, lambda e=exc: messagebox.showerror(
                    "解析失败", f"模型返回的不是有效 JSON：{e}"))
            except Exception as exc:  # noqa: BLE001 - 后台线程兜底
                self.after(0, lambda e=exc: messagebox.showerror("解析失败", str(e)))
            finally:
                self.after(0, lambda: self.t_parse_btn.config(state="normal", text="AI 解析 →"))

        threading.Thread(target=do_parse, daemon=True).start()

    def _show_task_confirm(self, parsed):
        normalized = normalize_task_fields(parsed)
        W, H = 440, 280
        self.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - W) // 2
        y = self.winfo_y() + (self.winfo_height() - H) // 2

        win = tk.Toplevel(self)
        win.title("确认添加任务")
        win.geometry(f"{W}x{H}+{x}+{y}")
        win.configure(bg=PANEL)
        win.resizable(False, False)
        win.grab_set()

        tk.Label(win, text="解析结果 — 确认后添加任务",
                 font=SANS_B, bg=PANEL, fg=ACCENT2).pack(anchor="w", padx=16, pady=(14, 6))

        info = [
            ("书名/主题", normalized["title"]),
            ("类型",     normalized["genre"]),
            ("执行时间", normalized["time"]),
            ("重复",     normalized["repeat"]),
            ("章节数",   str(normalized["chapters"])),
            ("写作风格", normalized["style"]),
        ]
        grid = tk.Frame(win, bg=PANEL)
        grid.pack(fill="x", padx=16, pady=4)
        for i, (k, v) in enumerate(info):
            tk.Label(grid, text=k + "：", font=SANS, bg=PANEL, fg=FG2,
                     width=8, anchor="e").grid(row=i//2, column=(i%2)*2,
                                                sticky="e", padx=(10, 2), pady=3)
            tk.Label(grid, text=v, font=SANS_B, bg=PANEL, fg=FG,
                     anchor="w").grid(row=i//2, column=(i%2)*2+1, sticky="w", pady=3)

        btn_row = tk.Frame(win, bg=PANEL)
        btn_row.pack(pady=(10, 14))
        tk.Button(btn_row, text="取消", font=SANS, bg=CARD, fg=FG2,
                  relief="flat", cursor="hand2", padx=16, pady=5,
                  command=win.destroy
                  ).pack(side="left", padx=8)
        tk.Button(btn_row, text="确认添加任务", font=SANS_B,
                  bg=ACCENT, fg="#fff", activebackground="#c0392b",
                  relief="flat", cursor="hand2", padx=16, pady=5,
                  command=lambda p=normalized: (win.destroy(), self._confirm_add_task(p))
                  ).pack(side="left", padx=8)

    def _confirm_add_task(self, parsed):
        try:
            task = new_task(parsed)
        except ValueError as exc:
            messagebox.showerror("任务参数错误", str(exc))
            return
        with self._data_lock:
            self.data.setdefault("tasks", []).append(task)
            try:
                save_data(self.data)
            except OSError as exc:
                messagebox.showerror("保存失败", str(exc))
        self.t_nlp.delete(0, "end")
        self._refresh_task_tree()

    def _delete_task(self):
        sel = self.task_tree.selection()
        if not sel:
            return
        with self._data_lock:
            self.data["tasks"] = [t for t in self.data.get("tasks", [])
                                  if str(t.get("id")) != sel[0]]
            try:
                save_data(self.data)
            except OSError:
                pass
        self._refresh_task_tree()

    def _refresh_task_tree(self):
        self.task_tree.delete(*self.task_tree.get_children())
        used = set()
        for t in self.data.get("tasks", []):
            iid = str(t.get("id", ""))
            if not iid or iid in used:
                iid = f"{iid}-{len(used)}"
            used.add(iid)
            self.task_tree.insert("", "end", iid=iid,
                values=(t.get("title", ""), t.get("time", ""), t.get("repeat", ""),
                        t.get("chapters", ""), t.get("style", ""),
                        t.get("status", "待机")))

    # ── Page: Skills & Soul ───────────────────────────────────────────

    # ── Page: Skills (card grid) ──────────────────────────────────────

    def _build_page_skills(self):
        page = tk.Frame(self.content, bg=BG)
        self._pages["skills"] = page

        # Header
        hdr = tk.Frame(page, bg=PANEL)
        hdr.pack(fill="x", padx=12, pady=(12, 0))
        tk.Label(hdr, text="⚡  写作技能", font=TITLE_F,
                 bg=PANEL, fg=FG).pack(side="left", padx=14, pady=(10, 4))
        tk.Label(hdr, text="加载技能后写书时自动应用（含小说/故事），可多选叠加",
                 font=SANS, bg=PANEL, fg=FG2).pack(side="left", pady=(10, 4))

        # Category filter bar
        cat_bar = tk.Frame(page, bg=PANEL)
        cat_bar.pack(fill="x", padx=12, pady=(0, 8))
        self._cat_filter = tk.StringVar(value="全部")
        for cat in ["全部"] + list(SKILL_CATS.keys()):
            color = SKILL_CATS.get(cat, FG2)
            btn = tk.Button(cat_bar, text=cat, font=("Segoe UI", 8, "bold"),
                            bg=PANEL, fg=color,
                            activebackground=color, activeforeground="#fff",
                            relief="flat", cursor="hand2", padx=10, pady=4,
                            command=lambda c=cat: self._filter_skills(c))
            btn.pack(side="left", padx=(14 if cat == "全部" else 2, 0), pady=(0, 8))

        # Scrollable card grid
        outer = tk.Frame(page, bg=BG)
        outer.pack(fill="both", expand=True, padx=12)

        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        self._skills_inner = tk.Frame(canvas, bg=BG)
        self._skills_win_id = canvas.create_window((0, 0), window=self._skills_inner, anchor="nw")
        self._skills_inner.bind("<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
            lambda e: canvas.itemconfig(self._skills_win_id, width=e.width))
        def _wheel(event):
            if canvas.winfo_exists():
                canvas.yview_scroll(-1 * (event.delta // 120), "units")

        canvas.bind("<MouseWheel>", _wheel)
        canvas.bind("<Enter>", lambda e: canvas.focus_set())

        self._skills_canvas = canvas
        self._skill_vars = {}
        self._render_skill_cards("全部")

    def _filter_skills(self, cat):
        self._cat_filter.set(cat)
        self._render_skill_cards(cat)

    def _render_skill_cards(self, cat_filter):
        for w in self._skills_inner.winfo_children():
            w.destroy()
        self._skill_vars = {}

        skills = self.data.get("skills", [])
        if cat_filter != "全部":
            skills = [s for s in skills if s.get("cat") == cat_filter]

        COLS = 3
        for idx, skill in enumerate(skills):
            row_i, col_i = divmod(idx, COLS)
            enabled = skill.get("enabled", False)
            cat_color = SKILL_CATS.get(skill.get("cat", ""), FG2)
            card_bg = "#1a2e1a" if enabled else CARD

            card = tk.Frame(self._skills_inner, bg=card_bg, padx=0, pady=0)
            card.grid(row=row_i, column=col_i, padx=6, pady=6, sticky="nsew")
            self._skills_inner.columnconfigure(col_i, weight=1)

            # Color top bar (enabled → green, else cat color)
            bar_color = "#3a6e3a" if enabled else cat_color
            tk.Frame(card, bg=bar_color, height=3).pack(fill="x")

            body = tk.Frame(card, bg=card_bg, padx=12, pady=8)
            body.pack(fill="both", expand=True)

            # Top row: category tag + status badge
            top_row = tk.Frame(body, bg=card_bg)
            top_row.pack(fill="x")
            tk.Label(top_row, text=skill.get("cat", ""),
                     font=("Segoe UI", 7, "bold"), bg=cat_color,
                     fg="#fff", padx=5, pady=1).pack(side="left")
            if enabled:
                tk.Label(top_row, text="已加载", font=("Segoe UI", 7, "bold"),
                         bg="#3a6e3a", fg="#a6e3a1",
                         padx=5, pady=1).pack(side="right")

            # Skill name
            name_color = GREEN if enabled else FG
            tk.Label(body, text=skill["name"], font=("Segoe UI", 11, "bold"),
                     bg=card_bg, fg=name_color).pack(anchor="w", pady=(6, 2))

            # Description
            tk.Label(body, text=skill.get("desc", ""), font=("Segoe UI", 8),
                     bg=card_bg, fg=FG2, wraplength=180,
                     justify="left").pack(anchor="w")

            # Action button row
            btn_row = tk.Frame(body, bg=card_bg)
            btn_row.pack(fill="x", pady=(8, 2))

            if enabled:
                # 已加载 → 显示取消按钮
                tk.Button(btn_row, text="✕  取消加载",
                          font=("Segoe UI", 8), bg="#3a2020", fg="#f38ba8",
                          activebackground=ACCENT, activeforeground="#fff",
                          relief="flat", cursor="hand2", padx=8, pady=3,
                          command=lambda sid=skill["id"]: self._disable_skill(sid)
                          ).pack(side="left")
            else:
                # 未加载 → 显示加载按钮
                tk.Button(btn_row, text="＋  加载技能",
                          font=("Segoe UI", 8, "bold"), bg=cat_color, fg="#fff",
                          activebackground="#fff", activeforeground=cat_color,
                          relief="flat", cursor="hand2", padx=8, pady=3,
                          command=lambda sid=skill["id"], nm=skill["name"],
                                         sk=skill, cc=cat_color:
                              self._confirm_enable_skill(sid, nm, sk.get("desc", ""), cc)
                          ).pack(side="left")

    def _confirm_enable_skill(self, sid, name, desc, cat_color):
        """弹出确认对话框，用户确认后加载技能。"""
        W, H = 340, 200
        self.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - W) // 2
        y = self.winfo_y() + (self.winfo_height() - H) // 2
        win = tk.Toplevel(self)
        win.title("加载技能")
        win.geometry(f"{W}x{H}+{x}+{y}")
        win.configure(bg=PANEL)
        win.resizable(False, False)
        win.grab_set()

        tk.Label(win, text=f"加载技能：{name}", font=("Segoe UI", 12, "bold"),
                 bg=PANEL, fg=FG).pack(pady=(18, 4))
        tk.Label(win, text=desc, font=SANS, bg=PANEL, fg=FG2,
                 wraplength=290).pack(padx=20)
        tk.Label(win, text="加载后写书时将自动应用此技能。",
                 font=("Segoe UI", 8), bg=PANEL, fg=FG2).pack(pady=(6, 0))

        btn_row = tk.Frame(win, bg=PANEL)
        btn_row.pack(pady=16)
        tk.Button(btn_row, text="取消", font=SANS, bg=CARD, fg=FG2,
                  relief="flat", cursor="hand2", padx=16, pady=5,
                  command=win.destroy).pack(side="left", padx=6)
        tk.Button(btn_row, text="确认加载", font=SANS_B,
                  bg=cat_color, fg="#fff",
                  activebackground="#fff", activeforeground=cat_color,
                  relief="flat", cursor="hand2", padx=16, pady=5,
                  command=lambda: self._enable_skill(sid, win)
                  ).pack(side="left", padx=6)

    def _enable_skill(self, sid, win=None):
        with self._data_lock:
            for s in self.data["skills"]:
                if s["id"] == sid:
                    s["enabled"] = True
            ok = self._persist_data()
        if not ok:
            return
        if win:
            win.destroy()
        self._update_active_count()
        self._render_skill_cards(self._cat_filter.get())

    def _disable_skill(self, sid):
        with self._data_lock:
            for s in self.data["skills"]:
                if s["id"] == sid:
                    s["enabled"] = False
            ok = self._persist_data()
        if not ok:
            return
        self._update_active_count()
        self._render_skill_cards(self._cat_filter.get())

    def _persist_data(self) -> bool:
        try:
            with self._data_lock:
                save_data(self.data)
            return True
        except OSError as exc:
            messagebox.showerror("保存失败", str(exc))
            return False

    def _update_active_count(self):
        active = sum(1 for s in self.data.get("skills", []) if s.get("enabled"))
        if hasattr(self, "_active_lbl"):
            self._active_lbl.config(text=f"已启用 {active} 项技能")

    # ── Page: Soul ────────────────────────────────────────────────────

    def _build_page_soul(self):
        page = tk.Frame(self.content, bg=BG)
        self._pages["soul"] = page

        # Left: soul editor
        left = tk.Frame(page, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(16, 8), pady=16)

        tk.Label(left, text="✨  AI 写作灵魂", font=("Segoe UI", 14, "bold"),
                 bg=BG, fg=ACCENT2).pack(anchor="w")
        tk.Label(left, text="这是 AI 的底层人格设定，影响每一本书的气质与风格",
                 font=SANS, bg=BG, fg=FG2).pack(anchor="w", pady=(2, 12))

        self.soul_text = tk.Text(left, font=("Segoe UI", 10), bg=PANEL, fg=FG,
                                 insertbackground=FG, relief="flat",
                                 wrap="word", padx=14, pady=12)
        self.soul_text.pack(fill="both", expand=True)
        self.soul_text.insert("1.0", self.data.get("soul", DEFAULT_SOUL))

        btn_row = tk.Frame(left, bg=BG)
        btn_row.pack(fill="x", pady=(10, 0))
        tk.Button(btn_row, text="恢复默认", font=SANS, bg=CARD, fg=FG2,
                  relief="flat", cursor="hand2", padx=12, pady=6,
                  command=self._reset_soul).pack(side="left")
        tk.Button(btn_row, text="保存灵魂设定", font=SANS_B,
                  bg=ACCENT2, fg="#1a1a2e", activebackground="#d4813e",
                  relief="flat", cursor="hand2", padx=16, pady=6,
                  command=self._save_soul).pack(side="right")

        # Right: tips panel
        right = tk.Frame(page, bg=PANEL, width=260)
        right.pack(side="right", fill="y", padx=(0, 16), pady=16)
        right.pack_propagate(False)

        tk.Label(right, text="写作什么？", font=SANS_B,
                 bg=PANEL, fg=FG).pack(anchor="w", padx=16, pady=(16, 6))

        presets = [
            ("商业导师", "你是一位有20年实战经验的商业导师，善用真实案例，语言犀利直接，帮助读者解决实际问题。"),
            ("学术严谨", "你是一位学术研究者，文风严谨，论据充分，注重逻辑推理，引用权威资料，语言精准克制。"),
            ("故事高手", "你是一位擅长讲故事的作家，善于用叙事构建情感共鸣，文字生动，节奏感强，让读者欲罢不能。"),
            ("轻松博主", "你是一位受欢迎的知识博主，语言轻松幽默，善于把复杂知识讲得简单有趣，读者定位是普通大众。"),
            ("励志教练", "你是一位激励型作家，文字充满力量，善于触达读者内心深处，激发行动力和改变欲望。"),
        ]
        for name, soul in presets:
            def apply(s=soul):
                self.soul_text.delete("1.0", "end")
                self.soul_text.insert("1.0", s)
            tk.Button(right, text=name, font=SANS, bg=CARD, fg=FG,
                      activebackground=ACCENT2, activeforeground="#1a1a2e",
                      relief="flat", cursor="hand2", anchor="w", padx=12, pady=5,
                      command=apply).pack(fill="x", padx=12, pady=2)

        tk.Frame(right, bg=BORDER, height=1).pack(fill="x", padx=12, pady=10)
        tk.Label(right, text="提示：修改灵魂后点击「保存」\n再去写书，效果立刻生效。",
                 font=("Segoe UI", 8), bg=PANEL, fg=FG2,
                 justify="left").pack(anchor="w", padx=16)

        # Active skills count badge (referenced in _update_active_count)
        self._active_lbl = tk.Label(right, font=("Segoe UI", 8), bg=PANEL, fg=GREEN)
        self._active_lbl.pack(anchor="w", padx=16, pady=(6, 0))
        self._update_active_count()

    def _save_soul(self):
        with self._data_lock:
            self.data["soul"] = self.soul_text.get("1.0", "end").strip()
            ok = self._persist_data()
        if not ok:
            return
        messagebox.showinfo("已保存", "灵魂设定已保存，下次写书立刻生效。")

    def _reset_soul(self):
        self.soul_text.delete("1.0", "end")
        self.soul_text.insert("1.0", DEFAULT_SOUL)

    def _start_timer_worker(self):
        def worker():
            while True:
                try:
                    now = datetime.datetime.now()
                    for task in list(self.data.get("tasks", [])):
                        try:
                            with self._data_lock:
                                if not should_trigger(task, now):
                                    continue
                                mark_started(task, now)
                                save_data(self.data)
                            task_id = str(task.get("id", ""))
                            self.after(0, lambda t=task_id: self._trigger_task(t))
                        except Exception:  # noqa: BLE001 - 单个任务失败不能杀死调度线程
                            logging.exception("scheduled task check failed")
                except Exception:  # noqa: BLE001 - 调度线程兜底
                    logging.exception("scheduler loop failed")
                time.sleep(20)
        self._timer_thread = threading.Thread(target=worker, daemon=True)
        self._timer_thread.start()

    def _find_task(self, task_id):
        for task in self.data.get("tasks", []):
            if str(task.get("id")) == str(task_id):
                return task
        return None

    def _trigger_task(self, task_id):
        task = self._find_task(task_id)
        if task is None or not task.get("enabled", True):
            return
        if self._writing or (self._current_job and not self._current_job.done):
            with self._data_lock:
                if task_id not in self._pending_tasks:
                    self._pending_tasks.append(task_id)
                task["status"] = "排队中"
                self._save_tasks()
            self._refresh_task_tree()
            return
        self._launch_task(task)

    def _save_tasks(self):
        try:
            with self._data_lock:
                save_data(self.data)
        except OSError:
            logging.exception("save tasks failed")

    def _launch_task(self, task):
        task_id = str(task.get("id", ""))
        if task_id in self._pending_tasks:
            self._pending_tasks.remove(task_id)
        self._refresh_task_tree()
        self._show_page("write")
        task_title = task.get("title", "未命名")
        self.w_title.delete(0, "end")
        self.w_title.insert(0, task_title)
        genre = task.get("genre", "个人成长")
        if genre in GENRES:
            self.w_genre.set(genre)
        style = task.get("style", "轻松易读")
        if style in STYLES:
            self.w_style.set(style)
        self.w_scale.set(scale_key_for_chapters(task.get("chapters", 5)))
        self.w_brief.delete("1.0", "end")

        with self._data_lock:
            task["status"] = "运行中"
            self._save_tasks()
        # 崩溃/停止后重试：任务使用独立 session key，绝不接管同名人工断点。
        session_key = task_session_key(task_title, task_id)
        session_key = migrate_legacy_session(task_title, session_key, task_id)
        resume = session_has_progress(_load_session(session_key))
        started = self._start_writing(resume=resume, scheduled=True,
                                      resume_key=session_key,
                                      scheduled_task_id=task_id)
        if started and self._current_job:
            self._current_job.scheduled_task_id = task_id
        elif self._writing or (self._current_job and not self._current_job.done):
            with self._data_lock:
                task["status"] = "排队中"
                if task_id not in self._pending_tasks:
                    self._pending_tasks.append(task_id)
                self._save_tasks()
        else:
            with self._data_lock:
                task["status"] = "待机"
                self._save_tasks()
        self._refresh_task_tree()

    def _finish_scheduled_task(self, task_id, success):
        task = self._find_task(task_id)
        if task is None:
            return
        with self._data_lock:
            mark_finished(task, success)
            self._save_tasks()
        self._refresh_task_tree()

    def _start_next_pending(self):
        if self._writing or (self._current_job and not self._current_job.done):
            return
        while self._pending_tasks:
            task_id = self._pending_tasks.pop(0)
            task = self._find_task(task_id)
            if task is not None and task.get("enabled", True):
                self._launch_task(task)
                return

    # ── Page: Plaza ───────────────────────────────────────────────────

    def _build_page_plaza(self):
        page = tk.Frame(self.content, bg=BG)
        self._pages["plaza"] = page

        tk.Label(page, text="📚  作品广场", font=TITLE_F,
                 bg=BG, fg=FG).pack(anchor="w", padx=16, pady=(12, 4))
        tk.Label(page, text="演示功能：数据来自 plaza.json（未提交）或 plaza.example.json；"
                            "付费解锁需要数据库，不承诺真实支付",
                 font=SANS, bg=BG, fg=FG2, wraplength=900,
                 justify="left").pack(anchor="w", padx=16)

        if not self.plaza_books:
            tk.Label(page, text="未找到广场数据。可复制 plaza.example.json 为 plaza.json 后重启。",
                     font=SANS, bg=BG, fg=FG2).pack(anchor="w", padx=16, pady=24)
            return

        canvas = tk.Canvas(page, bg=BG, highlightthickness=0)
        vsb = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(fill="both", expand=True, padx=12, pady=8)

        inner = tk.Frame(canvas, bg=BG)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        cols = 3
        for idx, book in enumerate(self.plaza_books):
            row, col = divmod(idx, cols)
            card = tk.Frame(inner, bg=CARD, padx=14, pady=12,
                            relief="flat", bd=0)
            card.grid(row=row, column=col, padx=8, pady=8, sticky="nsew")
            inner.columnconfigure(col, weight=1)

            # Color band by genre
            colors = [ACCENT, ACCENT2, "#7c6af7", "#52c41a", "#00b4d8", "#e76f51"]
            band = tk.Frame(card, bg=colors[idx % len(colors)], height=4)
            band.pack(fill="x", pady=(0, 8))

            tk.Label(card, text=book["title"], font=("Segoe UI", 11, "bold"),
                     bg=CARD, fg=FG, wraplength=180).pack(anchor="w")
            tk.Label(card, text=f"作者：{book['author']}", font=("Segoe UI", 8),
                     bg=CARD, fg=FG2).pack(anchor="w")
            tk.Label(card, text=book["preview"][:60] + "...", font=("Segoe UI", 8),
                     bg=CARD, fg=FG2, wraplength=180).pack(anchor="w", pady=(6, 8))

            bottom = tk.Frame(card, bg=CARD)
            bottom.pack(fill="x")
            price_text = "免费" if book["free"] else f"¥{book['price']}"
            price_color = GREEN if book["free"] else ACCENT2
            tk.Label(bottom, text=price_text, font=SANS_B,
                     bg=CARD, fg=price_color).pack(side="left")

            purchased = book["id"] in self.data.get("purchased", [])
            if purchased:
                tk.Label(bottom, text="已解锁 ✓", font=SANS,
                         bg=CARD, fg=GREEN).pack(side="right")
            elif not book["free"] and not db_available():
                tk.Label(bottom, text="需配置数据库", font=("Segoe UI", 8),
                         bg=CARD, fg=FG2).pack(side="right")
            else:
                action = "免费阅读" if book["free"] else f"付费解锁 ¥{book['price']}"
                tk.Button(bottom, text=action, font=("Segoe UI", 8),
                          bg=ACCENT if not book["free"] else CARD,
                          fg="#fff" if not book["free"] else FG2,
                          activebackground="#c0392b",
                          relief="flat", cursor="hand2", padx=8,
                          command=lambda b=book: self._open_book(b)).pack(side="right")

    def _open_book(self, book):
        purchased = book["id"] in self.data.get("purchased", [])

        if book["free"] or purchased:
            url = book.get("url", "")
            pwd = book.get("pwd", "")
            if not url:
                messagebox.showinfo("即将上线", f"《{book['title']}》的阅读链接暂未配置，敬请期待。")
                return
            if pwd:
                self._open_with_password(book["title"], url, pwd)
            else:
                webbrowser.open(url)
        elif not db_available():
            messagebox.showinfo(
                "付费示例未启用",
                "付费解锁示例需要 MySQL 与 LOBSTER_DB_* 配置。\n"
                "本仓库不承诺真实支付，可先阅读免费示例书籍。")
        else:
            self._show_unlock_window(book)

    def _open_with_password(self, title, url, pwd):
        """Show password dialog then open browser."""
        W, H = 360, 180
        self.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - W) // 2
        y = self.winfo_y() + (self.winfo_height() - H) // 2
        win = tk.Toplevel(self)
        win.title("阅读密码")
        win.geometry(f"{W}x{H}+{x}+{y}")
        win.configure(bg=PANEL)
        win.resizable(False, False)
        win.grab_set()

        tk.Label(win, text=f"《{title}》", font=SANS_B, bg=PANEL, fg=FG).pack(pady=(18, 4))
        tk.Label(win, text="该文档需要输入以下访问密码：", font=SANS, bg=PANEL, fg=FG2).pack()

        pwd_frame = tk.Frame(win, bg=PANEL)
        pwd_frame.pack(pady=10)
        pwd_lbl = tk.Label(pwd_frame, text=pwd, font=("Consolas", 14, "bold"),
                           bg=BG, fg=ACCENT2, padx=16, pady=6, relief="flat")
        pwd_lbl.pack(side="left", padx=(0, 8))
        def copy_pwd():
            win.clipboard_clear()
            win.clipboard_append(pwd)
            copy_btn.config(text="已复制 ✓")
        copy_btn = tk.Button(pwd_frame, text="复制", font=SANS, bg=CARD, fg=FG2,
                             relief="flat", cursor="hand2", padx=10, pady=5,
                             command=copy_pwd)
        copy_btn.pack(side="left")

        def open_and_close():
            webbrowser.open(url)
            win.destroy()
        tk.Button(win, text="打开阅读链接 →", font=SANS_B, bg=ACCENT2, fg="#fff",
                  relief="flat", cursor="hand2", padx=16, pady=5,
                  command=open_and_close).pack(pady=(0, 14))

    def _show_unlock_window(self, book):
        """弹出未购买书籍的激活窗口。"""
        W, H = 560, 520
        self.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - W) // 2
        y = max(20, self.winfo_y() + (self.winfo_height() - H) // 2)
        win = tk.Toplevel(self)
        win.title(book["title"])
        win.geometry(f"{W}x{H}+{x}+{y}")
        win.configure(bg=BG)
        win.resizable(True, True)
        win.minsize(480, 460)

        tk.Label(win, text=book["title"], font=("Segoe UI", 14, "bold"),
                 bg=BG, fg=FG).pack(pady=(16, 2))
        tk.Label(win, text=f"作者：{book['author']}", font=SANS,
                 bg=BG, fg=FG2).pack()
        ttk.Separator(win).pack(fill="x", padx=20, pady=10)

        txt = scrolledtext.ScrolledText(win, font=MONO, bg="#0a0a14", fg=FG,
                                        relief="flat", wrap="word", height=5)
        txt.pack(fill="x", expand=False, padx=20)
        txt.insert("end", book["preview"] + "\n\n")
        txt.insert("end", "\n" + "▓" * 28 + "\n\n  内容已加密锁定\n  输入激活码后解锁全文")
        txt.configure(state="disabled")
        self._build_unlock_panel(win, book)

    def _build_unlock_panel(self, win, book):
        panel = tk.Frame(win, bg=PANEL)
        panel.pack(fill="x", padx=20, pady=(8, 16))

        # 微信获取激活码提示
        tip = tk.Frame(panel, bg="#1e2d1e")
        tip.pack(fill="x", pady=(10, 8))
        tk.Label(tip, text="获取激活码方式", font=SANS_B,
                 bg="#1e2d1e", fg=GREEN).pack(anchor="w", padx=10, pady=(8, 2))
        if WECHAT_CONTACT:
            contact_text = f"添加微信  {WECHAT_CONTACT}  →  备注「龙虾写书」→ 获取激活码"
        else:
            contact_text = "请联系部署方获取激活码（可通过 WECHAT_CONTACT 环境变量配置联系方式）"
        tk.Label(tip, text=contact_text,
                 font=("Segoe UI", 10), bg="#1e2d1e", fg=FG,
                 wraplength=460, justify="left").pack(anchor="w", padx=10)
        tk.Label(tip, text=f"书籍定价  ¥{book['price']}",
                 font=SANS, bg="#1e2d1e", fg=ACCENT2).pack(anchor="w", padx=10, pady=(0, 8))

        # 激活码输入
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x", pady=(4, 10))
        tk.Label(row, text="激活码：", font=SANS, bg=PANEL, fg=FG2).pack(side="left", padx=(10, 4))
        code_var = tk.StringVar()
        code_entry = tk.Entry(row, textvariable=code_var, font=("Consolas", 11),
                              bg=BG, fg=FG, insertbackground=FG, relief="flat",
                              width=22)
        code_entry.pack(side="left", ipady=4)
        code_entry.focus_set()

        msg_lbl = tk.Label(panel, text="", font=("Segoe UI", 9), bg=PANEL)
        msg_lbl.pack(anchor="w", padx=10)

        def do_activate():
            code = code_var.get().strip()
            if not code:
                msg_lbl.config(text="请输入激活码", fg=ACCENT)
                return
            btn.config(state="disabled", text="验证中...")
            msg_lbl.config(text="正在连接服务器...", fg=FG2)

            def verify():
                ok, msg = db_verify_code(code, book["id"])
                def update():
                    btn.config(state="normal", text="立即激活")
                    if ok:
                        with self._data_lock:
                            purchased = self.data.setdefault("purchased", [])
                            if book["id"] not in purchased:
                                purchased.append(book["id"])
                            try:
                                save_data(self.data)
                            except OSError as exc:
                                msg_lbl.config(
                                    text="激活成功，但本地记录保存失败；激活码已被使用，请联系部署方。",
                                    fg=ACCENT)
                                messagebox.showerror("保存失败", str(exc), parent=win)
                                return
                        win.destroy()
                        url = book.get("url", "")
                        pwd = book.get("pwd", "")
                        if url:
                            if pwd:
                                self._open_with_password(book["title"], url, pwd)
                            else:
                                webbrowser.open(url)
                        else:
                            messagebox.showinfo("解锁成功", f"《{book['title']}》已解锁！")
                    else:
                        msg_lbl.config(text=f"✗  {msg}", fg=ACCENT)
                self.after(0, update)
            threading.Thread(target=verify, daemon=True).start()

        btn = tk.Button(row, text="立即激活", font=SANS_B,
                        bg=ACCENT, fg="#fff", activebackground="#c0392b",
                        relief="flat", cursor="hand2", padx=14, pady=4,
                        command=do_activate)
        btn.pack(side="left", padx=8)
        win.bind("<Return>", lambda e: do_activate())

    # ── Settings dialog ───────────────────────────────────────────────

    def _open_settings(self):
        win = tk.Toplevel(self)
        win.title("设置")
        win.geometry("520x430")
        win.configure(bg=PANEL)
        win.resizable(False, False)
        win.grab_set()

        tk.Label(win, text="API 设置", font=("Segoe UI", 13, "bold"),
                 bg=PANEL, fg=FG).pack(anchor="w", padx=20, pady=(18, 6))
        tk.Label(win, text="推荐通过 DEEPSEEK_API_KEY 环境变量配置；"
                            "此处填写的 Key 仅在本次运行有效，不会写入磁盘。",
                 font=("Segoe UI", 9), bg=PANEL, fg=FG2,
                 wraplength=470, justify="left").pack(anchor="w", padx=20, pady=(0, 8))

        env_key = bool((os.getenv("DEEPSEEK_API_KEY") or "").strip())
        try:
            current_base = validate_base_url(self.data.get("base_url") or DEFAULT_BASE_URL)
        except ConfigError:
            current_base = DEFAULT_BASE_URL

        def field(label, default, show=None, note=""):
            tk.Label(win, text=label, font=SANS, bg=PANEL, fg=FG2).pack(
                anchor="w", padx=20)
            e = tk.Entry(win, font=("Consolas", 10), bg=BG, fg=FG,
                         insertbackground=FG, relief="flat", show=show)
            e.pack(fill="x", padx=20, pady=(2, 10), ipady=5)
            e.insert(0, default)
            if note:
                tk.Label(win, text=note, font=("Segoe UI", 8),
                         bg=PANEL, fg=FG2).pack(anchor="w", padx=20, pady=(0, 6))
            return e

        e_key = field(
            "API Key", "",
            show="*",
            note="已通过 DEEPSEEK_API_KEY 配置（环境变量优先）" if env_key
            else "当前未检测到环境变量；可在此临时填写，或设置 DEEPSEEK_API_KEY",
        )
        e_url = field("Base URL", current_base,
                      note="远程地址必须使用 HTTPS；本地回环地址允许 HTTP")
        e_model = field("模型", self.data.get("model", "deepseek-chat"))

        tk.Label(win, text="兼容 OpenAI 格式接口（DeepSeek / Kimi / Qwen 等）",
                 font=("Segoe UI", 8), bg=PANEL, fg=FG2).pack(anchor="w", padx=20)

        def save():
            typed = e_key.get().strip()
            raw_url = e_url.get().strip() or DEFAULT_BASE_URL
            try:
                new_base = validate_base_url(raw_url)
            except ConfigError as exc:
                messagebox.showerror("Base URL 配置错误", str(exc), parent=win)
                return
            with self._data_lock:
                if typed:
                    self.data["api_key"] = typed
                self.data["base_url"] = new_base
                self.data["model"] = e_model.get().strip() or "deepseek-chat"
                try:
                    save_data(self.data)
                except OSError as exc:
                    messagebox.showerror("保存失败", str(exc), parent=win)
                    return
            messagebox.showinfo(
                "已保存",
                "设置已保存。API Key 未写入磁盘，重启后请使用 DEEPSEEK_API_KEY 环境变量。",
                parent=win)
            win.destroy()

        tk.Button(win, text="保存", font=SANS_B, bg=ACCENT, fg="#fff",
                  activebackground="#c0392b", relief="flat",
                  cursor="hand2", pady=8, command=save).pack(
                      fill="x", padx=20, pady=14)




def _chapter_header(pdf, fn, st, W, text, sz=18):
    """渲染章节标题页眉样式。"""
    ac = st["accent"]
    bar_h = max(32, sz * 2.2)
    pdf.set_fill_color(*ac)
    pdf.rect(0, 0, 8, bar_h, "F")
    pdf.set_font(fn, size=sz)
    pdf.set_text_color(*st["chapter_fg"])
    pdf.set_xy(14, bar_h * 0.3)
    pdf.cell(0, sz * 0.7, text, new_x="LMARGIN", new_y="NEXT")
    pdf.set_draw_color(*ac)
    pdf.set_line_width(0.4)
    y = bar_h - 4
    pdf.line(14, y, W - 14, y)
    pdf.ln(3)
    pdf.ln(8)


# ── Entry ─────────────────────────────────────────────────────────────────────

def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = LobsterBookApp()
    app.mainloop()


if __name__ == "__main__":
    main()
