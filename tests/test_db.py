"""激活码校验：fake connection，不连数据库。"""

from lobster.db import verify_activation_code


class FakeCursor:
    def __init__(self, row=None, rowcount=0, fail_on=None):
        self.row = row
        self.rowcount = rowcount
        self.fail_on = fail_on
        self.executed = []
        self.closed = False

    def execute(self, sql, params=None):
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("database boom")
        self.executed.append((sql, params))

    def fetchone(self):
        return self.row

    def close(self):
        self.closed = True


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def run(code, book_id, cursor):
    conn = FakeConn(cursor)
    ok, msg = verify_activation_code(code, book_id, connect=lambda: conn)
    return ok, msg, conn


def test_valid_code_consumed():
    cursor = FakeCursor(row=(0, 0), rowcount=1)
    ok, msg, conn = run(" abc ", 3, cursor)
    assert ok is True
    assert msg == "激活成功"
    assert conn.committed is True
    assert conn.closed is True
    assert cursor.closed is True
    update = [sql for sql, _ in cursor.executed if sql.startswith("UPDATE")][0]
    assert "used=0" in update
    assert cursor.executed[-1][1] == ("ABC", 3)


def test_unknown_code():
    ok, msg, conn = run("NOPE", 1, FakeCursor(row=None))
    assert ok is False
    assert "无效" in msg
    assert conn.closed is True


def test_used_code_rejected_without_update():
    cursor = FakeCursor(row=(0, 1), rowcount=1)
    ok, msg, conn = run("CODE", 1, cursor)
    assert ok is False
    assert "已被使用" in msg
    assert not any(sql.startswith("UPDATE") for sql, _ in cursor.executed)


def test_wrong_book_rejected():
    cursor = FakeCursor(row=(5, 0), rowcount=1)
    ok, msg, _ = run("CODE", 2, cursor)
    assert ok is False
    assert "不适用" in msg


def test_lost_race_rolls_back():
    cursor = FakeCursor(row=(0, 0), rowcount=0)
    ok, msg, conn = run("CODE", 1, cursor)
    assert ok is False
    assert "已被使用" in msg
    assert conn.rolled_back is True
    assert conn.committed is False


def test_exception_returns_safe_message_and_closes():
    cursor = FakeCursor(row=(0, 0), rowcount=1, fail_on="UPDATE")
    ok, msg, conn = run("CODE", 1, cursor)
    assert ok is False
    assert msg == "服务器连接异常，请稍后重试"
    assert "boom" not in msg
    assert conn.rolled_back is True
    assert conn.closed is True
    assert cursor.closed is True


def test_empty_code_does_not_connect():
    called = []
    ok, msg = verify_activation_code("  ", 1, connect=lambda: called.append(1))
    assert ok is False
    assert "请输入" in msg
    assert called == []