"""打包/依赖声明检查：MySQL 8 caching_sha2_password 需要 cryptography。"""

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def test_requirements_declare_mysql_auth_dependency():
    text = read("requirements.txt").lower()
    assert "pymysql" in text
    assert "cryptography" in text
    assert "fpdf2" in text


def test_pyproject_declares_same_runtime_dependencies():
    text = read("pyproject.toml").lower()
    assert "pymysql" in text
    assert "cryptography" in text
    assert "fpdf2" in text


def test_readme_documents_mysql_and_deepseek_key():
    text = read("README.md")
    assert "DEEPSEEK_API_KEY" in text
    assert "MySQL 8" in text
    assert "cryptography" in text