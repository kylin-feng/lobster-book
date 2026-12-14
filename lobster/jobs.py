"""并发写书队列的纯逻辑辅助。"""

from typing import Iterable


def clearable_job_ids(jobs: dict) -> list:
    """只允许清理“已完成且成功保存”的任务；停止/失败/未落盘任务保留。"""
    return [jid for jid, job in jobs.items()
            if getattr(job, "done", False) and getattr(job, "success", False)
            and getattr(job, "saved_path", "")]


def stopped_job_ids(jobs: dict) -> list:
    return [jid for jid, job in jobs.items()
            if getattr(job, "done", False)
            and not (getattr(job, "success", False) and getattr(job, "saved_path", ""))]


def count_by_status(jobs: Iterable) -> dict:
    result = {"running": 0, "done": 0, "stopped": 0}
    for job in jobs:
        if getattr(job, "done", False):
            result["done" if getattr(job, "success", False) else "stopped"] += 1
        else:
            result["running"] += 1
    return result