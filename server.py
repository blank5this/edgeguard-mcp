import asyncio
import json
import time
try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError as exc:
    if exc.name != 'mcp.server.fastmcp':
        raise
    from mcp.server.mcpserver import MCPServer as FastMCP
from core.observability import log_event, new_trace_id
from core.security import RiskLevel, SecurityGuard
from core.state_machine import TaskStateMachine
from drivers.base import Waypoint
from drivers.mock_driver import MockRobotDriver

mcp = FastMCP("EdgeGuard-Robot-MCP")

# 默认使用纯 Python 模拟器；接入 ROS 2 Docker 后可无缝替换为 Ros2BridgeDriver
driver = MockRobotDriver(fault_rate=0.15, move_delay=0.5)
guard = SecurityGuard(confirm_ttl_sec=60, dedup_window_sec=5.0)
runtime = TaskStateMachine(driver=driver, db_path="edgeguard_tasks.db")


@mcp.tool()
async def get_robot_status() -> str:
    """[L0 只读] 查询机器人当前位置、电量和运行状态。"""
    trace_id = new_trace_id()
    t0 = time.time()
    status = await driver.get_status()
    res = status.model_dump_json()
    log_event(trace_id, "tool_call", "get_robot_status", "ok", (time.time() - t0) * 1000, status.model_dump())
    return res


@mcp.tool()
async def request_move_to(x: float, y: float) -> str:
    """
    [L2 高危] 请求控制机器人移动到指定坐标。
    物理移动属于高危操作，不会直接执行，而是返回 confirm_token；
    必须向用户二次确认后，调用 confirm_action 才会真正执行。
    """
    trace_id = new_trace_id()
    params = {"x": x, "y": y}
    ok, msg = guard.check_idempotency("request_move_to", params)
    if not ok:
        log_event(trace_id, "security_block", "request_move_to", "dedup_blocked", detail=msg)
        return f"⛔ {msg}"

    pending = guard.create_confirmation(
        action="move_to",
        params=params,
        summary=f"控制机器人移动至坐标 ({x}, {y})",
        risk_level=RiskLevel.L2_HIGH_RISK,
    )
    log_event(trace_id, "hitl_pending", "request_move_to", "awaiting_confirm", detail={"token": pending.token})
    return (
        f"⚠️ 安全拦截（L2 高危物理操作）：{pending.summary}。\n"
        f"请向用户二次确认；用户同意后，调用 confirm_action(token='{pending.token}') 执行（60 秒内有效）。"
    )


@mcp.tool()
async def confirm_action(token: str) -> str:
    """执行已通过人工二次确认的高危指令。"""
    trace_id = new_trace_id()
    t0 = time.time()
    pending, err = guard.consume_confirmation(token)
    if err or pending is None:
        log_event(trace_id, "hitl_reject", "confirm_action", "failed", detail=err)
        return f"❌ {err}"

    try:
        if pending.action == "move_to":
            result = await driver.move_to(pending.params["x"], pending.params["y"])
        elif pending.action == "start_patrol":
            waypoints = [Waypoint(**w) for w in pending.params["waypoints"]]
            task_id = runtime.create_patrol_task(waypoints)
            asyncio.create_task(runtime.run_task(task_id))
            result = f"✅ 巡检任务已启动，task_id='{task_id}'。请通过 get_task_status 查询进度。"
        else:
            result = f"未知指令类型: {pending.action}"

        log_event(trace_id, "tool_exec", pending.action, "ok", (time.time() - t0) * 1000, result)
        return result
    except Exception as exc:
        log_event(trace_id, "tool_exec", pending.action, "error", (time.time() - t0) * 1000, str(exc))
        return f"❌ 执行异常：{exc}（建议检查机器人状态后决定是否重试）"


@mcp.tool()
async def request_patrol(waypoints_json: str) -> str:
    """
    [L2 高危] 请求创建多航点异步巡检任务（支持持久化与断点续跑）。
    waypoints_json 示例: '[{"name":"客厅","x":1,"y":2},{"name":"走廊","x":5,"y":2}]'
    """
    trace_id = new_trace_id()
    try:
        raw = json.loads(waypoints_json)
        waypoints = [Waypoint(**item).model_dump() for item in raw]
    except Exception as exc:
        return f"❌ 参数解析失败，请提供合法的 JSON 数组：{exc}"

    pending = guard.create_confirmation(
        action="start_patrol",
        params={"waypoints": waypoints},
        summary=f"启动包含 {len(waypoints)} 个航点的巡检任务",
        risk_level=RiskLevel.L2_HIGH_RISK,
    )
    log_event(trace_id, "hitl_pending", "request_patrol", "awaiting_confirm", detail={"token": pending.token})
    return (
        f"⚠️ 安全拦截（L2 高危长任务）：{pending.summary}。\n"
        f"请向用户二次确认后调用 confirm_action(token='{pending.token}') 启动任务。"
    )


@mcp.tool()
async def get_task_status(task_id: str) -> str:
    """[L0 只读] 查询异步巡检任务的当前进度、状态与失败原因。"""
    task = runtime.get_task(task_id)
    if not task:
        return f"❌ 未找到任务: {task_id}"
    return json.dumps(task, ensure_ascii=False)


@mcp.tool()
async def resume_patrol_task(task_id: str) -> str:
    """[L1 标准] 对因故障暂停（PAUSED）的巡检任务执行断点续跑。"""
    task = runtime.get_task(task_id)
    if not task:
        return f"❌ 未找到任务: {task_id}"
    if task["status"] == "COMPLETED":
        return f"任务 {task_id} 已完成，无需续跑。"
    asyncio.create_task(runtime.run_task(task_id))
    return f"🔄 已触发任务 {task_id} 断点续跑（将从第 {task['completed_steps'] + 1} 个航点继续执行）。"


@mcp.tool()
async def emergency_stop() -> str:
    """[L1 应急] 无需二次确认，立即触发机器人紧急制动。"""
    return await driver.emergency_stop()


if __name__ == "__main__":
    mcp.run()
