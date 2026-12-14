"""配置解析测试：不读取真实环境，全部传入 env 映射。"""

import os

import pytest

from lobster.config import (
    ConfigError,
    DbConfig,
    author_name,
    env_int,
    resolve_api_key,
    resolve_data_dir,
    validate_base_url,
    wechat_contact,
)


def test_env_int_empty_and_invalid():
    assert env_int("X", 3306, {}) == 3306
    assert env_int("X", 3306, {"X": ""}) == 3306
    assert env_int("X", 3306, {"X": "3307"}) == 3307
    with pytest.raises(ConfigError):
        env_int("X", 3306, {"X": "abc"})


def test_db_config_does_not_raise_on_empty_port():
    cfg = DbConfig.from_env({"LOBSTER_DB_PORT": ""})
    assert cfg.port == 3306
    assert cfg.is_configured() is False
    cfg2 = DbConfig.from_env({"LOBSTER_DB_USER": "lobster"})
    assert cfg2.is_configured() is True


def test_validate_base_url():
    assert validate_base_url("https://api.deepseek.com/") == "https://api.deepseek.com"
    assert validate_base_url("http://localhost:11434") == "http://localhost:11434"
    assert validate_base_url("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"
    with pytest.raises(ConfigError):
        validate_base_url("http://example.com")
    with pytest.raises(ConfigError):
        validate_base_url("ftp://example.com")
    with pytest.raises(ConfigError):
        validate_base_url("")


def test_api_key_env_wins_over_saved():
    assert resolve_api_key("saved", {"DEEPSEEK_API_KEY": "env"}) == "env"
    assert resolve_api_key("saved", {}) == "saved"
    assert resolve_api_key("", {}) == ""
    assert resolve_api_key("", {"DEEPSEEK_API_KEY": "  env  "}) == "env"


def test_data_dir_override_and_platforms(tmp_path):
    override = str(tmp_path / "data")
    assert resolve_data_dir({"LOBSTER_DATA_DIR": override}) == override
    win = resolve_data_dir({"APPDATA": "C:/Users/x/AppData/Roaming"}, platform="win32")
    assert win.endswith("LobsterBook")
    linux = resolve_data_dir({"XDG_DATA_HOME": "/tmp/xdg"}, platform="linux")
    assert linux == os.path.join("/tmp/xdg", "lobster-book")


def test_author_and_wechat():
    assert author_name({"AUTHOR_NAME": " 张三 "}) == "张三"
    assert author_name({}) == ""
    assert wechat_contact({"WECHAT_CONTACT": " abc "}) == "abc"
    assert wechat_contact({}) == ""