"""环境变量配置解析。

所有解析都在函数/`from_env()` 中完成，模块导入时不做可能失败的转换。
"""

import os
import sys
from dataclasses import dataclass
from typing import Mapping, Optional
from urllib.parse import urlparse

DEFAULT_BASE_URL = "https://api.deepseek.com"
APP_DIR_NAME = "LobsterBook"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class ConfigError(ValueError):
    """配置缺失或格式错误。"""


def env_int(name: str, default: int, env: Optional[Mapping[str, str]] = None) -> int:
    """读取整数环境变量；空串回退默认值，非法值抛 ConfigError。"""
    env = os.environ if env is None else env
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} 必须是整数，当前值：{raw!r}") from exc


def env_float(name: str, default: float, env: Optional[Mapping[str, str]] = None) -> float:
    env = os.environ if env is None else env
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} 必须是数字，当前值：{raw!r}") from exc


@dataclass(frozen=True)
class DbConfig:
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = ""
    password: str = ""
    database: str = "lobster_book"
    charset: str = "utf8mb4"
    connect_timeout: int = 8

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "DbConfig":
        env = os.environ if env is None else env
        return cls(
            host=env.get("LOBSTER_DB_HOST", "127.0.0.1") or "127.0.0.1",
            port=env_int("LOBSTER_DB_PORT", 3306, env),
            user=env.get("LOBSTER_DB_USER", "") or "",
            password=env.get("LOBSTER_DB_PASSWORD", "") or "",
            database=env.get("LOBSTER_DB_NAME", "lobster_book") or "lobster_book",
            connect_timeout=env_int("LOBSTER_DB_CONNECT_TIMEOUT", 8, env),
        )

    def is_configured(self) -> bool:
        return bool(self.user.strip())

    def as_kwargs(self) -> dict:
        return {
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": self.password,
            "database": self.database,
            "charset": self.charset,
            "connect_timeout": self.connect_timeout,
        }


def validate_base_url(url: str) -> str:
    """只允许 HTTPS；本地回环地址允许 HTTP。返回去掉尾部斜杠的地址。"""
    raw = (url or "").strip()
    if not raw:
        raise ConfigError("Base URL 不能为空")
    parsed = urlparse(raw)
    if parsed.scheme not in ("https", "http"):
        raise ConfigError("Base URL 必须以 https:// 开头")
    if not parsed.netloc:
        raise ConfigError(f"Base URL 格式不正确：{raw!r}")
    host = parsed.hostname or ""
    if parsed.scheme == "http" and host not in LOCAL_HOSTS:
        raise ConfigError("远程 Base URL 必须使用 HTTPS，HTTP 仅允许本地回环地址")
    return raw.rstrip("/")


def resolve_api_key(saved_key: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """API Key 优先级：环境变量 > 本地旧配置。环境变量始终覆盖文件。"""
    env = os.environ if env is None else env
    env_key = (env.get("DEEPSEEK_API_KEY") or "").strip()
    if env_key:
        return env_key
    return (saved_key or "").strip()


def resolve_data_dir(env: Optional[Mapping[str, str]] = None, platform: Optional[str] = None) -> str:
    """返回可写的用户数据目录（不创建目录）。"""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    override = (env.get("LOBSTER_DATA_DIR") or "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    home = os.path.expanduser("~")
    if platform.startswith("win"):
        base = (env.get("APPDATA") or "").strip() or os.path.join(home, "AppData", "Roaming")
        return os.path.join(base, APP_DIR_NAME)
    if platform == "darwin":
        return os.path.join(home, "Library", "Application Support", APP_DIR_NAME)
    base = (env.get("XDG_DATA_HOME") or "").strip() or os.path.join(home, ".local", "share")
    return os.path.join(base, "lobster-book")


def resolve_books_dir(env: Optional[Mapping[str, str]] = None,
                      platform: Optional[str] = None) -> str:
    return os.path.join(resolve_data_dir(env, platform), "books")


def resolve_plaza_file(env: Optional[Mapping[str, str]] = None) -> str:
    """广场数据文件：优先 LOBSTER_PLAZA_FILE，其次仓库内 plaza.json。

    源码运行时使用仓库根目录；从 wheel 安装时使用当前工作目录，方便用户提供
    plaza.json / plaza.example.json。
    """
    env = os.environ if env is None else env
    override = (env.get("LOBSTER_PLAZA_FILE") or "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if (os.path.exists(os.path.join(root, "plaza.example.json"))
            or os.path.exists(os.path.join(root, "plaza.json"))):
        return os.path.join(root, "plaza.json")
    return os.path.abspath("plaza.json")


def author_name(env: Optional[Mapping[str, str]] = None) -> str:
    env = os.environ if env is None else env
    return (env.get("AUTHOR_NAME") or "").strip()


def wechat_contact(env: Optional[Mapping[str, str]] = None) -> str:
    env = os.environ if env is None else env
    return (env.get("WECHAT_CONTACT") or "").strip()