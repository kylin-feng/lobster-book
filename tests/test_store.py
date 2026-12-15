"""本地数据持久化：Key 不落盘、损坏备份、原子写入、结构校验。"""

import json
import os

from lobster.store import (
    data_lock,
    load_data,
    redact_sensitive_text,
    safe_filename,
    save_book_text,
    save_data,
    write_text_atomic,
)

# 运行期拼接假 Key，避免仓库源码里出现符合密钥特征的字面量。
FAKE_KEY = "sk" + "-" + "abcdefgh12345678"


def _defaults():
    return {
        "model": "deepseek-chat",
        "tasks": [],
        "soul": "默认灵魂",
        "skills": [{"id": 1, "name": "A", "prompt": "p", "enabled": False}],
        "api_key": "",
        "base_url": "https://api.deepseek.com",
        "purchased": [],
        "world": {"characters": "", "locations": "", "plot": "", "rules": "", "misc": ""},
    }


def test_load_missing_returns_defaults(tmp_path):
    data = load_data(str(tmp_path / "none.json"), _defaults(), env={})
    assert data["soul"] == "默认灵魂"
    assert data["api_key"] == ""


def test_env_key_overrides_saved(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(json.dumps({"api_key": "saved-key", "model": "m1"}), encoding="utf-8")
    data = load_data(str(path), _defaults(), env={"DEEPSEEK_API_KEY": "env-key"})
    assert data["api_key"] == "env-key"
    assert data["model"] == "m1"


def test_saved_key_used_when_env_absent(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(json.dumps({"api_key": "saved-key"}), encoding="utf-8")
    assert load_data(str(path), _defaults(), env={})["api_key"] == "saved-key"


def test_save_never_writes_api_key(tmp_path):
    path = tmp_path / "lobster_data.json"
    data = _defaults()
    data["api_key"] = "super-secret"
    save_data(data, str(path))
    text = path.read_text(encoding="utf-8")
    assert "super-secret" not in text
    parsed = json.loads(text)
    assert "api_key" not in parsed
    # 原内存对象不被修改
    assert data["api_key"] == "super-secret"
    leftovers = [p for p in os.listdir(tmp_path) if p.endswith(".tmp")]
    assert leftovers == []


def test_corrupt_file_is_backed_up(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text("{broken", encoding="utf-8")
    backups = []
    data = load_data(str(path), _defaults(), env={}, backups=backups)
    assert data["soul"] == "默认灵魂"
    backup_files = [p for p in os.listdir(tmp_path) if ".corrupt-" in p]
    assert len(backup_files) == 1
    assert len(backups) == 1
    assert path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["soul"] == "默认灵魂"


def test_unparseable_backup_redacts_secrets(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(
        f'{{"api_key": "{FAKE_KEY}", "device_id": "dev-123",\n'
        ' "proxy": "http://user:pass@host", "model": "m1", broken',
        encoding="utf-8")
    backups = []
    load_data(str(path), _defaults(), env={}, backups=backups)
    assert len(backups) == 1
    backup_text = open(backups[0], encoding="utf-8").read()
    assert FAKE_KEY not in backup_text
    assert "dev-123" not in backup_text
    assert "user:pass" not in backup_text
    assert "<redacted>" in backup_text
    assert '"model": "m1"' in backup_text


def test_utf16_unparseable_backup_redacts_secrets(tmp_path):
    path = tmp_path / "lobster_data.json"
    content = (
        '{"api_key": "' + FAKE_KEY + '", "device_id": "dev-123", '
        '"proxy": "http://user:pass@host", broken'
    )
    path.write_bytes(content.encode("utf-16"))
    backups = []
    load_data(str(path), _defaults(), env={}, backups=backups)
    assert len(backups) == 1
    backup_text = open(backups[0], encoding="utf-8").read()
    assert FAKE_KEY not in backup_text
    assert "dev-123" not in backup_text
    assert "user:pass" not in backup_text


def test_unquoted_api_key_backup_is_redacted(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(f"api_key={FAKE_KEY}\n{{broken", encoding="utf-8")
    backups = []
    load_data(str(path), _defaults(), env={}, backups=backups)
    assert len(backups) == 1
    backup_text = open(backups[0], encoding="utf-8").read()
    assert FAKE_KEY not in backup_text
    assert "api_key=<redacted>" in backup_text


def test_non_dict_json_backup_is_redacted(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(f'["{FAKE_KEY}"]', encoding="utf-8")
    backups = []
    data = load_data(str(path), _defaults(), env={}, backups=backups)
    assert data["soul"] == "默认灵魂"
    assert len(backups) == 1
    backup_text = open(backups[0], encoding="utf-8").read()
    assert FAKE_KEY not in backup_text
    assert "sk-<redacted>" in backup_text


def test_redact_sensitive_text_keeps_unrelated_fields():
    text = '{"api_key": "secret with space", "pwd": "book-password", "note": "keep"}'
    redacted = redact_sensitive_text(text)
    assert "secret with space" not in redacted
    assert "book-password" not in redacted
    assert '"note": "keep"' in redacted


def test_world_is_deep_merged(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(json.dumps({"world": {"characters": "主角"}}), encoding="utf-8")
    data = load_data(str(path), _defaults(), env={})
    assert data["world"]["characters"] == "主角"
    assert "locations" in data["world"]


def test_save_book_text_and_filename(tmp_path):
    path = save_book_text("书名/带*非法字符", "# 正文", str(tmp_path / "books"))
    assert os.path.exists(path)
    assert os.path.basename(path) == "书名_带_非法字符.md"
    assert open(path, encoding="utf-8").read() == "# 正文"


def test_safe_filename_limits_length():
    assert len(safe_filename("a" * 200)) <= 60
    assert safe_filename("") == "book"


def test_write_text_atomic_no_temp_left(tmp_path):
    path = tmp_path / "out.txt"
    write_text_atomic(str(path), "hello")
    assert path.read_text(encoding="utf-8") == "hello"
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


def test_save_deepcopy_happens_under_lock(tmp_path):
    path = str(tmp_path / "lobster_data.json")

    class Probe:
        def __deepcopy__(self, memo):
            assert data_lock(path)._is_owned(), "deepcopy 必须在 save_data 的锁内执行"
            return "copied"

    save_data({"probe": Probe()}, path)
    assert json.loads(open(path, encoding="utf-8").read())["probe"] == "copied"


def test_load_data_rejects_invalid_field_types(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(json.dumps({
        "api_key": 123,
        "tasks": None,
        "skills": {},
        "purchased": 42,
        "world": [],
        "model": {"x": 1},
        "soul": 999,
    }), encoding="utf-8")
    data = load_data(str(path), _defaults(), env={})
    assert data["api_key"] == ""
    assert data["tasks"] == []
    assert data["skills"] == _defaults()["skills"]
    assert data["purchased"] == []
    assert data["world"] == _defaults()["world"]
    assert data["model"] == "deepseek-chat"
    assert data["soul"] == "默认灵魂"
    backups = [p for p in os.listdir(tmp_path) if ".corrupt-" in p]
    assert len(backups) == 1
    assert path.exists()
    rewritten = json.loads(path.read_text(encoding="utf-8"))
    assert rewritten["soul"] == "默认灵魂"
    assert "api_key" not in rewritten

    # 再次读取必须仍能拿到本次清洗后的合法字段，而不是整体回退
    again = load_data(str(path), _defaults(), env={})
    assert again["soul"] == "默认灵魂"
    assert again["tasks"] == []
    assert again["world"] == _defaults()["world"]


def test_load_data_keeps_valid_fields_when_others_invalid(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(json.dumps({
        "tasks": [{"id": "a"}],
        "soul": "自定义灵魂",
        "purchased": ["not-int"],
    }), encoding="utf-8")
    data = load_data(str(path), _defaults(), env={})
    assert data["tasks"] == [{"id": "a"}]
    assert data["soul"] == "自定义灵魂"
    assert data["purchased"] == []
    # 清洗结果立即写回，第二次启动仍保留合法字段
    again = load_data(str(path), _defaults(), env={})
    assert again["tasks"] == [{"id": "a"}]
    assert again["soul"] == "自定义灵魂"


def test_legacy_sensitive_keys_are_dropped_and_not_written_back(tmp_path):
    path = tmp_path / "lobster_data.json"
    path.write_text(json.dumps({
        "soul": "自定义灵魂",
        "api_key": "legacy-secret",
        "device_id": "old-device",
        "proxy": "http://old-proxy",
        "plaza_books": [{"pwd": "old-password"}],
    }), encoding="utf-8")
    data = load_data(str(path), _defaults(), env={})
    assert data["soul"] == "自定义灵魂"
    assert "device_id" not in data
    assert "proxy" not in data
    assert "plaza_books" not in data
    active = path.read_text(encoding="utf-8")
    assert "legacy-secret" not in active
    assert "old-device" not in active
    backup_text = "".join(
        open(tmp_path / name, encoding="utf-8").read()
        for name in os.listdir(tmp_path) if ".corrupt-" in name)
    assert "legacy-secret" not in backup_text
    assert "old-device" not in backup_text


def test_save_data_strips_deprecated_sensitive_keys(tmp_path):
    path = tmp_path / "lobster_data.json"
    data = _defaults()
    data.update({"device_id": "d", "proxy": "http://x", "plaza_books": [{"pwd": "p"}]})
    save_data(data, str(path))
    written = json.loads(path.read_text(encoding="utf-8"))
    assert "device_id" not in written
    assert "proxy" not in written
    assert "plaza_books" not in written


def test_book_filename_collisions_do_not_overwrite(tmp_path):
    books = tmp_path / "books"
    first = save_book_text("书名/甲", "第一本", str(books))
    second = save_book_text("书名:甲", "第二本", str(books))
    third = save_book_text("书名/甲", "第三本", str(books))
    assert len({first, second, third}) == 3
    assert "第一本" in open(first, encoding="utf-8").read()
    assert "第二本" in open(second, encoding="utf-8").read()
    assert "第三本" in open(third, encoding="utf-8").read()


def test_book_filename_supports_job_suffix(tmp_path):
    books = tmp_path / "books"
    first = save_book_text("同名", "A", str(books), suffix="job1")
    second = save_book_text("同名", "B", str(books), suffix="job2")
    assert first != second
    assert os.path.basename(first) == "同名_job1.md"
    assert os.path.basename(second) == "同名_job2.md"


def test_concurrent_book_saves_do_not_overwrite(tmp_path):
    import threading

    books = tmp_path / "books"
    barrier = threading.Barrier(2)
    results = []

    def worker(text):
        barrier.wait()
        results.append(save_book_text("同名", text, str(books), suffix="same"))

    threads = [threading.Thread(target=worker, args=(text,)) for text in ("甲", "乙")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 2
    assert len(set(results)) == 2
    contents = "".join(open(path, encoding="utf-8").read() for path in results)
    assert "甲" in contents and "乙" in contents