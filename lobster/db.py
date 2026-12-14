"""广场激活码校验：原子消费、可靠关闭、错误不泄露数据库细节。"""

import logging
from typing import Callable, Optional

from .config import ConfigError, DbConfig

try:  # 可选依赖
    import pymysql
    HAS_PYMYSQL = True
except ImportError:  # pragma: no cover - 在无依赖环境走分支
    pymysql = None
    HAS_PYMYSQL = False

logger = logging.getLogger(__name__)


def db_available() -> bool:
    if not HAS_PYMYSQL:
        return False
    try:
        return DbConfig.from_env().is_configured()
    except ConfigError:
        return False


def _default_connect():
    if not HAS_PYMYSQL:
        raise ImportError("PyMySQL 未安装")
    config = DbConfig.from_env()
    if not config.is_configured():
        raise ConfigError("未配置数据库连接，请设置 LOBSTER_DB_USER 等环境变量")
    return pymysql.connect(**config.as_kwargs())


def _normalize_code(code: str) -> str:
    return (code or "").strip().upper()


def verify_activation_code(code: str, book_id: int,
                           connect: Optional[Callable] = None,
                           log: Optional[logging.Logger] = None) -> tuple:
    """验证并消费激活码。返回 (success, message)。

    book_id=0 的激活码可解锁任意书；特定 book_id 只能解锁对应书。
    使用单条带 used=0 条件的 UPDATE 保证并发下只有一个请求成功。
    """
    log = log or logger
    normalized = _normalize_code(code)
    if not normalized:
        return False, "请输入激活码"
    if len(normalized) > 128:
        return False, "激活码格式不正确"
    try:
        book_id = int(book_id)
    except (TypeError, ValueError):
        return False, "书籍编号不正确"

    if connect is None:
        if not HAS_PYMYSQL:
            return False, "数据库模块未安装（pip install PyMySQL）"
        try:
            if not DbConfig.from_env().is_configured():
                return False, "未配置数据库连接（LOBSTER_DB_*）"
        except ConfigError:
            return False, "未配置数据库连接（LOBSTER_DB_*）"
        connect = _default_connect

    conn = None
    cursor = None
    try:
        conn = connect()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT book_id, used FROM activation_codes WHERE code=%s",
            (normalized,),
        )
        row = cursor.fetchone()
        if not row:
            return False, "激活码无效"
        db_book_id, used = row[0], row[1]
        if used:
            return False, "该激活码已被使用"
        if int(db_book_id) != 0 and int(db_book_id) != book_id:
            return False, "该激活码不适用于此书籍"

        cursor.execute(
            "UPDATE activation_codes SET used=1, used_at=NOW() "
            "WHERE code=%s AND used=0 AND (book_id=0 OR book_id=%s)",
            (normalized, book_id),
        )
        if getattr(cursor, "rowcount", 0) != 1:
            conn.rollback()
            return False, "该激活码已被使用"
        conn.commit()
        return True, "激活成功"
    except Exception as exc:  # noqa: BLE001 - 统一安全文案
        log.warning("activation verify failed: %s", exc)
        if conn is not None:
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001 - 回滚失败不覆盖原始错误
                pass
        return False, "服务器连接异常，请稍后重试"
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:  # noqa: BLE001
                pass
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass