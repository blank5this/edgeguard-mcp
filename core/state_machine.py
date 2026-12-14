import asyncio
import json
import sqlite3
import time
import uuid
from typing import Any
from drivers.base import RobotDriver, Waypoint


class TaskStateMachine:
    """
    基于 SQLite 的长任务异步状态机：
    - 状态流转: PENDING -> RUNNING -> PAUSED / FAILED -> COMPLETED
    - 支持子步骤持久化（Checkpoint）与失败/中断后的断点续跑（resume_task）
    """

    def __init__(self, driver: RobotDriver, db_path: str = "edgeguard_tasks.db"):
        self.driver = driver
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS patrol_tasks (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    waypoints_json TEXT NOT NULL,
                    current_index INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def create_patrol_task(self, waypoints: list[Waypoint]) -> str:
        task_id = f"patrol-{uuid.uuid4().hex[:8]}"
        now = time.time()
        wp_json = json.dumps([w.model_dump() for w in waypoints], ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO patrol_tasks (task_id, status, waypoints_json, current_index, last_error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (task_id, "PENDING", wp_json, 0, None, now, now),
            )
            conn.commit()
        return task_id

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM patrol_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if not row:
            return None
        waypoints = json.loads(row["waypoints_json"])
        return {
            "task_id": row["task_id"],
            "status": row["status"],
            "total_steps": len(waypoints),
            "completed_steps": row["current_index"],
            "waypoints": waypoints,
            "last_error": row["last_error"],
            "updated_at": row["updated_at"],
        }

    def _update_task(self, task_id: str, status: str, current_index: int, last_error: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE patrol_tasks
                SET status = ?, current_index = ?, last_error = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (status, current_index, last_error, time.time(), task_id),
            )
            conn.commit()

    async def run_task(self, task_id: str, max_retries: int = 1) -> dict[str, Any]:
        """执行或从上次中断的 current_index 断点续跑。"""
        task = self.get_task(task_id)
        if not task:
            raise ValueError(f"任务不存在: {task_id}")
        if task["status"] == "COMPLETED":
            return task

        waypoints = [Waypoint(**w) for w in task["waypoints"]]
        idx = task["completed_steps"]
        self._update_task(task_id, "RUNNING", idx, None)

        while idx < len(waypoints):
            wp = waypoints[idx]
            attempt = 0
            step_ok = False
            last_err = ""

            while attempt <= max_retries:
                try:
                    await self.driver.move_to(wp.x, wp.y)
                    step_ok = True
                    break
                except Exception as exc:
                    last_err = f"航点 [{wp.name}]({wp.x}, {wp.y}) 执行失败: {exc}"
                    attempt += 1
                    if attempt <= max_retries:
                        await asyncio.sleep(0.2 * attempt)  # 退避重试

            if not step_ok:
                self._update_task(task_id, "PAUSED", idx, last_err)
                return self.get_task(task_id)

            idx += 1
            self._update_task(task_id, "RUNNING", idx, None)

        self._update_task(task_id, "COMPLETED", idx, None)
        return self.get_task(task_id)
