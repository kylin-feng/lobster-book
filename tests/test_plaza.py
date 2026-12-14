"""广场数据：仓库只允许演示数据，过滤不安全链接。"""

import json
import os

from lobster.plaza import load_plaza, load_plaza_with_fallback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_example_data_has_no_secrets_or_real_links():
    books = load_plaza(os.path.join(ROOT, "plaza.example.json"))
    assert len(books) == 2
    for book in books:
        assert book["pwd"] == ""
        assert book["url"].startswith("https://example.com/")


def test_http_and_credential_urls_are_dropped(tmp_path):
    path = tmp_path / "plaza.json"
    path.write_text(json.dumps([
        {"id": 1, "title": "HTTP", "url": "http://example.com/x", "free": True},
        {"id": 2, "title": "凭据", "url": "https://user:pass@example.com/x", "free": True},
        {"id": 3, "title": "OK", "url": "https://example.com/x", "free": True},
    ]), encoding="utf-8")
    books = load_plaza(str(path))
    assert [b["title"] for b in books] == ["HTTP", "凭据", "OK"]
    assert books[0]["url"] == ""
    assert books[1]["url"] == ""
    assert books[2]["url"] == "https://example.com/x"


def test_malformed_data_returns_empty(tmp_path):
    path = tmp_path / "plaza.json"
    path.write_text("{broken", encoding="utf-8")
    assert load_plaza(str(path)) == []


def test_non_list_data_returns_empty(tmp_path):
    path = tmp_path / "plaza.json"
    path.write_text('{"books": "nope"}', encoding="utf-8")
    assert load_plaza(str(path)) == []


def test_fallback_to_example(tmp_path):
    example = tmp_path / "plaza.example.json"
    example.write_text(json.dumps([{"id": 1, "title": "示例", "free": True}]), encoding="utf-8")
    books = load_plaza_with_fallback(str(tmp_path / "plaza.json"))
    assert len(books) == 1
    assert books[0]["title"] == "示例"


def test_price_makes_book_free_consistently(tmp_path):
    path = tmp_path / "plaza.json"
    path.write_text(json.dumps([{"id": 1, "title": "A", "price": 0, "free": False}]),
                    encoding="utf-8")
    assert load_plaza(str(path))[0]["free"] is True