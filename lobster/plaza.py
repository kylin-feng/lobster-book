"""作品广场数据加载：仓库只带演示数据，真实链接/密码由部署方配置。"""

import json
import os
from typing import Optional
from urllib.parse import urlparse


def _normalize_book(raw: dict, index: int) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()
    if not title:
        return None
    try:
        book_id = int(raw.get("id", index + 1))
    except (TypeError, ValueError):
        book_id = index + 1
    try:
        price = float(raw.get("price") or 0)
    except (TypeError, ValueError):
        price = 0.0
    url = str(raw.get("url") or "").strip()
    if url:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username or parsed.password:
            url = ""
    return {
        "id": book_id,
        "title": title,
        "author": str(raw.get("author") or "演示作者").strip(),
        "price": price,
        "preview": str(raw.get("preview") or "").strip(),
        "free": bool(raw.get("free")) or price <= 0,
        # 密码只允许来自未提交的 plaza.json，仓库示例里始终为空。
        "pwd": str(raw.get("pwd") or "").strip(),
        "url": url,
    }


def load_plaza(path: str) -> list:
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return []
    if isinstance(raw, dict):
        raw = raw.get("books", [])
    if not isinstance(raw, list):
        return []
    books = []
    for index, item in enumerate(raw):
        book = _normalize_book(item, index)
        if book is not None:
            books.append(book)
    return books


def load_plaza_with_fallback(primary: str) -> list:
    """优先读 plaza.json，不存在时回退 plaza.example.json。"""
    books = load_plaza(primary)
    if books:
        return books
    directory = os.path.dirname(os.path.abspath(primary))
    return load_plaza(os.path.join(directory, "plaza.example.json"))