"""导出纯函数：Markdown 清理、页面推荐、TXT、字体与成本估算。"""

from lobster.exporting import (
    chapters_from_markdown,
    contains_cjk,
    estimate_book_cost,
    find_cjk_font,
    markdown_to_txt,
    recommend_page_size,
    strip_md,
    toc_entries,
)


def test_strip_md_removes_common_syntax():
    raw = "# 标题\n\n**加粗** 和 *斜体*，`代码`，[链接](https://x) ![图](a.png)\n> 引用\n---\n~~删除~~"
    text = strip_md(raw)
    assert "**" not in text
    assert "*斜体*" not in text
    assert "`" not in text
    assert "https://x" not in text
    assert "![图]" not in text
    assert "引用" in text
    assert "删除" in text


def test_chapters_and_recommendation():
    small = "# 书\n\n## 第一章\n正文"
    assert chapters_from_markdown(small) == ["第一章"]
    assert recommend_page_size(small) == "A5"

    medium = "# 书\n" + "\n".join(f"## 第{i}章\n" + "字" * 1000 for i in range(5))
    assert recommend_page_size(medium) == "B5"

    large = "# 书\n" + "\n".join(f"## 第{i}章\n" + "字" * 2000 for i in range(9))
    assert recommend_page_size(large) == "A4"


def test_outline_chapter_is_excluded():
    text = "## 大纲\n内容\n## 第一章\n正文"
    assert chapters_from_markdown(text) == ["第一章"]


def test_toc_keeps_part_and_chapter_hierarchy():
    text = "# 书名\n\n# 第一部分\n## 第一章\n正文\n## 第二章\n正文\n# 第二部分\n## 第三章\n正文"
    assert toc_entries(text, "书名") == [
        (1, "第一部分"), (2, "第一章"), (2, "第二章"),
        (1, "第二部分"), (2, "第三章"),
    ]


def test_toc_skips_outline():
    text = "# 书名\n## 大纲\n内容\n## 第一章\n正文"
    assert toc_entries(text, "书名") == [(2, "第一章")]


def test_markdown_to_txt_contains_meta_and_sections():
    text = markdown_to_txt("# 书\n## 第一章\n**重点**内容", "书", "作者",
                           "副标题", "前言内容", "后记内容")
    assert "《书》" in text
    assert "作者：作者" in text
    assert "副标题：副标题" in text
    assert "前言内容" in text
    assert "第一章" in text
    assert "重点内容" in text
    assert text.rstrip().endswith("后记内容")


def test_find_cjk_font_first_existing(tmp_path):
    missing = str(tmp_path / "missing.ttf")
    present = tmp_path / "present.ttf"
    present.write_text("fake", encoding="utf-8")
    assert find_cjk_font([missing, str(present)]) == str(present)
    assert find_cjk_font([missing]) is None


def test_contains_cjk():
    assert contains_cjk("中文") is True
    assert contains_cjk("english") is False


def test_estimate_book_cost_counts_both_tokens():
    est = estimate_book_cost("小册子  约1万字")
    assert est["requests"] == 13
    assert est["input_tokens"] > 0
    assert est["output_tokens"] > 0
    assert est["cost_cny"] > 0


def test_estimate_large_book_has_more_requests():
    small = estimate_book_cost("小册子  约1万字")
    large = estimate_book_cost("巨著  约100万字")
    assert large["requests"] > small["requests"]