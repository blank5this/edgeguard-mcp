import pytest
from core.security import SecurityGuard
from core.state_machine import TaskStateMachine
from drivers.base import Waypoint
from drivers.mock_driver import MockRobotDriver


def test_hitl_confirmation_and_one_time_use():
    guard = SecurityGuard(confirm_ttl_sec=60, dedup_window_sec=5.0)
    pending = guard.create_confirmation("move_to", {"x": 3, "y": 4}, "移动到 (3,4)")

    item, err = guard.consume_confirmation(pending.token)
    assert err == ""
    assert item is not None
    assert item.params == {"x": 3, "y": 4}

    # 同一 token 不可二次消费
    item2, err2 = guard.consume_confirmation(pending.token)
    assert item2 is None
    assert "无效" in err2


def test_idempotency_blocks_duplicate_calls():
    guard = SecurityGuard(dedup_window_sec=5.0)
    ok1, _ = guard.check_idempotency("request_move_to", {"x": 1, "y": 2})
    ok2, msg2 = guard.check_idempotency("request_move_to", {"x": 1, "y": 2})
    assert ok1 is True
    assert ok2 is False
    assert "防重拦截" in msg2


@pytest.mark.asyncio
async def test_patrol_task_checkpoint_and_resume(tmp_path):
    db_file = str(tmp_path / "test_tasks.db")
    driver = MockRobotDriver(fault_rate=0.0, move_delay=0.0)
    runtime = TaskStateMachine(driver=driver, db_path=db_file)

    waypoints = [
        Waypoint(name="A点", x=1.0, y=1.0),
        Waypoint(name="B点", x=2.0, y=2.0),
        Waypoint(name="C点", x=3.0, y=3.0),
    ]
    task_id = runtime.create_patrol_task(waypoints)

    # 第一次运行：在第一个点前强制注入故障（重试 0 次直接暂停）
    driver.trigger_next_failure()
    paused = await runtime.run_task(task_id, max_retries=0)
    assert paused["status"] == "PAUSED"
    assert paused["completed_steps"] == 0
    assert paused["last_error"] is not None

    # 断点续跑：恢复后顺利跑完 3 个点
    done = await runtime.run_task(task_id, max_retries=0)
    assert done["status"] == "COMPLETED"
    assert done["completed_steps"] == 3
    status = await driver.get_status()
    assert (status.x, status.y) == (3.0, 3.0)
