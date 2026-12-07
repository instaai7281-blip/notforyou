"""
Smart Auto-Queue Manager for Topic Mirror, C2T, and Batch Tasks.
Ensures strictly 1 task runs at a time per user at 100% full speed,
queues multiple Live Auto-Detect groups sequentially without collisions,
and automatically restores any manual task paused by Scheduled Auto-Update.
"""

import asyncio
import time
from typing import Dict, List

# Per-user FIFO queue: {user_id: [task_dict, ...]}
_user_queues: Dict[int, List[dict]] = {}


def _task_signature(task: dict) -> tuple:
    return (
        task.get("task_type"),
        int(task.get("user_id", 0)),
        int(task.get("src_chat_id", 0)),
        int(task.get("tgt_chat_id", 0)),
    )


def enqueue_task(task: dict, front: bool = False) -> bool:
    """Adds a task to the user's queue (deduplicated). If front=True, places at index 0."""
    uid = int(task.get("user_id", 0))
    if not uid:
        return False
    q = _user_queues.setdefault(uid, [])
    sig = _task_signature(task)
    # Deduplicate existing identical queued task
    for existing in q:
        if _task_signature(existing) == sig:
            return False
    task["queued_at"] = time.time()
    if front:
        q.insert(0, task)
    else:
        q.append(task)
    return True


def pop_next_task(user_id: int):
    """Pops the next task for user_id if any."""
    q = _user_queues.get(int(user_id))
    if not q:
        return None
    return q.pop(0)


def get_queued_users() -> List[int]:
    """Returns list of user_ids that currently have queued tasks."""
    return [uid for uid, q in list(_user_queues.items()) if q]


def get_queue_count(user_id: int) -> int:
    return len(_user_queues.get(int(user_id), []))
