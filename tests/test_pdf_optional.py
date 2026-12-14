"""可选中文字体下的真实 PDF 渲染冒烟测试；无字体时跳过。"""

import pytest

from lobster.exporting import find_cjk_font

fpdf = pytest.importorskip("fpdf")


def test_fpdf2_renders_chinese_with_found_font(tmp_path):
    font = find_cjk_font()
    if not font:
        pytest.skip("本机没有可用的中文字体")
    pdf = fpdf.FPDF(unit="mm", format=(148, 210))
    pdf.add_page()
    pdf.add_font("CN", "", font)
    pdf.set_font("CN", size=11)
    pdf.multi_cell(120, 7, "中文正文测试：龙虾写书")
    path = tmp_path / "test.pdf"
    pdf.output(str(path))
    assert path.exists()
    assert path.stat().st_size > 500