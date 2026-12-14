"""队列清理规则：只清理成功任务，停止/失败任务保留。"""

from types import SimpleNamespace

from lobster.jobs import clearable_job_ids, count_by_status, stopped_job_ids


def make(done, success, saved_path="books/ok.md"):
    return SimpleNamespace(done=done, success=success, saved_path=saved_path)


def test_clearable_job_ids_only_success():
    jobs = {
        "ok": make(True, True),
        "stopped": make(True, False),
        "unsaved": make(True, True, ""),
        "running": make(False, False),
    }
    assert clearable_job_ids(jobs) == ["ok"]
    assert stopped_job_ids(jobs) == ["stopped", "unsaved"]


def test_count_by_status():
    counts = count_by_status([make(True, True), make(True, False), make(False, False)])
    assert counts == {"running": 1, "done": 1, "stopped": 1}