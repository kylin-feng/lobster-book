"""导出相关纯函数：Markdown 清理、页面推荐、TXT 组装、字体查找、成本估算。"""

import os
import re
from typing import Iterable, Optional

from .defaults import BOOK_SCALES

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")

DEFAULT_PRICE_INPUT_USD_PER_M = 0.27
DEFAULT_PRICE_OUTPUT_USD_PER_M = 1.10
DEFAULT_USD_TO_CNY = 7.2

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FONT_CANDIDATES = [
    os.path.join(_REPO_ROOT, "assets", "fonts", "NotoSansSC-Regular.otf"),
    os.path.join(_REPO_ROOT, "assets", "fonts", "NotoSansCJKsc-Regular.otf"),
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
]


def contains_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


def strip_md(text: str) -> str:
    """去掉 Markdown 语法，供 PDF 纯文本渲染使用。"""
    text = re.sub(r"```[^\n]*\n?", "", text)
    text = re.sub(r"```", "", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*{3}(.+?)\*{3}", r"\1", text)
    text = re.sub(r"_{3}(.+?)_{3}", r"\1", text)
    text = re.sub(r"\*{2}(.+?)\*{2}", r"\1", text)
    text = re.sub(r"_{2}(.+?)_{2}", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    text = re.sub(r"_(.+?)_", r"\1", text)
    text = re.sub(r"~~(.+?)~~", r"\1", text)
    text = re.sub(r"^[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"^>\s?", "  ", text, flags=re.MULTILINE)
    text = re.sub(r"!\[([^\]]*)\]\([^\)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^\)]*\)", r"\1", text)
    return text


def chapters_from_markdown(book_text: str) -> list:
    chapters = []
    for line in (book_text or "").split("\n"):
        if line.startswith("## ") and not line.startswith("## 大纲"):
            chapters.append(line[3:].strip())
    return chapters


def toc_entries(book_text: str, book_title: str = "") -> list:
    """目录条目：[("# 部分" 层级 1, "## 章" 层级 2)]，跳过书名行与大纲。"""
    entries = []
    title_skipped = False
    for line in (book_text or "").split("\n"):
        if line.startswith("# "):
            name = line[2:].strip()
            if not title_skipped:
                title_skipped = True
                if not book_title or name == book_title:
                    continue
            if name:
                entries.append((1, name))
        elif line.startswith("## "):
            name = line[3:].strip()
            if name and not name.startswith("大纲"):
                entries.append((2, name))
    return entries


def recommend_page_size(book_text: str) -> str:
    chapters = len(chapters_from_markdown(book_text))
    words = len((book_text or "").replace("\n", ""))
    if chapters <= 4 or words < 4000:
        return "A5"
    if chapters <= 8 or words < 12000:
        return "B5"
    return "A4"


def _to_txt(md: str) -> str:
    out = []
    for line in (md or "").split("\n"):
        if line.startswith("# "):
            out += ["", "=" * 50, line[2:].strip(), "=" * 50, ""]
        elif line.startswith("## "):
            out += ["", "-" * 40, line[3:].strip(), "-" * 40, ""]
        elif line.startswith("### "):
            out += ["", "  【" + line[4:].strip() + "】", ""]
        else:
            out.append(re.sub(r"\*\*(.+?)\*\*", r"\1", line))
    return "\n".join(out)


def markdown_to_txt(book_text: str, title: str, author: str = "", subtitle: str = "",
                    preface: str = "", postscript: str = "") -> str:
    """组装与 PDF 同时导出的纯文本版本。"""
    parts = [f"《{title}》\n作者：{author}\n"]
    if subtitle:
        parts.append(f"副标题：{subtitle}\n")
    parts.append("\n" + "=" * 50 + "\n\n")
    if preface:
        parts.append(f"前言\n\n{preface}\n\n" + "=" * 50 + "\n\n")
    parts.append(_to_txt(book_text))
    if postscript:
        parts.append("\n\n" + "=" * 50 + "\n\n后记\n\n" + postscript)
    parts.append("\n")
    return "".join(parts)


def find_cjk_font(candidates: Optional[Iterable[str]] = None, exists=os.path.exists) -> Optional[str]:
    """返回第一个存在的中文字体路径；仓库可放置 assets/fonts/NotoSansSC-Regular.otf。"""
    for path in (candidates if candidates is not None else DEFAULT_FONT_CANDIDATES):
        if path and exists(path):
            return path
    return None


def estimate_book_cost(scale_key: str, price_input_usd_per_m: float = DEFAULT_PRICE_INPUT_USD_PER_M,
                       price_output_usd_per_m: float = DEFAULT_PRICE_OUTPUT_USD_PER_M,
                       usd_to_cny: float = DEFAULT_USD_TO_CNY) -> dict:
    """粗略估算请求数、输入/输出 token 与人民币成本。"""
    cfg = BOOK_SCALES[scale_key]
    depth, shape = cfg["depth"], cfg["shape"]
    if depth == 1:
        gen_reqs = 1
        write_reqs = shape[0]
    elif depth == 2:
        gen_reqs = 1 + shape[0]
        write_reqs = shape[0] * shape[1]
    else:
        gen_reqs = 1 + shape[0] + shape[0] * shape[1]
        write_reqs = shape[0] * shape[1] * shape[2]
    total_reqs = gen_reqs + write_reqs
    input_tokens = gen_reqs * 500 + write_reqs * 2400
    output_tokens = gen_reqs * 250 + write_reqs * 1100
    cost_usd = (
        input_tokens / 1_000_000 * price_input_usd_per_m
        + output_tokens / 1_000_000 * price_output_usd_per_m
    )
    return {
        "requests": total_reqs,
        "gen_requests": gen_reqs,
        "write_requests": write_reqs,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_cny": cost_usd * usd_to_cny,
    }