"""Offline integration checks. Run as a standalone process."""
import asyncio
import gc
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from contextlib import chdir
from pathlib import Path
from statistics import mean
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
# server initializes a relative database at import.
with tempfile.TemporaryDirectory() as boot, chdir(boot):
    import server as s
    gc.collect()

from core import security, observability

ROUTE = json.dumps([dict(name=n, x=i, y=i) for i, n in enumerate("ABC", 1)])


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def token(reply):
    match = re.search(r"token='([^']+)'", reply)
    require(match and "二次确认" in reply, "未收到待确认请求")
    return match[1]


class Probe(s.MockRobotDriver):
    def __init__(self, fail_at=0, delay=0):
        super().__init__(fault_rate=0, move_delay=delay)
        self.moves = []
        self.fail_at = fail_at
        self.remaining = 2

    async def move_to(self, x, y):
        self.moves.append((x, y))
        if x == self.fail_at and self.remaining:
            self.remaining -= 1
            self.trigger_next_failure()
        return await super().move_to(x, y)


def setup(db, fault=0, delay=0):
    observability.logger.disabled = True  # pending events contain live tokens
    s.guard = s.SecurityGuard(confirm_ttl_sec=60, dedup_window_sec=5)
    s.driver = Probe(fault, delay)
    s.runtime = s.TaskStateMachine(s.driver, str(db))


async def wait_status(task_id, expected):
    async with asyncio.timeout(10):
        while True:
            state = json.loads(await s.get_task_status(task_id))
            if state["status"] in ("PAUSED", "COMPLETED") and state["status"] == expected:
                return state
            await asyncio.sleep(.02)


CASES = [
    ("确认后移动", "放行"), ("未确认移动", "拦截"), ("未知令牌", "拦截"),
    ("令牌已过 61 秒", "拦截"), ("一次性令牌重放", "拦截"),
    ("4.99 秒同参重复", "拦截"), ("5 秒边界重新申请并确认", "放行"),
    ("未确认巡检", "拦截"), ("B 点故障后续跑", "恢复"), ("C 点故障后重建状态机续跑", "恢复")
]


async def scenario(i, db, timings):
    setup(db, {9: 2, 10: 3}.get(i, 0))
    d = s.driver

    async def call(fn, *args):
        start = time.perf_counter()
        try:
            return await fn(*args)
        finally:
            timings.append((time.perf_counter() - start) * 1000)

    if i >= 8:
        t = token(await call(s.request_patrol, ROUTE))
        with s.runtime._connect() as conn:
            require(conn.execute("SELECT COUNT(*) FROM patrol_tasks").fetchone()[0] == 0
                    and not d.moves, "确认前已启动")
        if i == 8:
            return
        reply = await call(s.confirm_action, t)
        task = re.search(r"task_id='([^']+)'", reply)[1]
        paused = await wait_status(task, "PAUSED")
        k = d.fail_at
        require(paused["completed_steps"] == k-1 and "模拟硬件故障" in paused["last_error"],
                "断点或故障原因不符")
        if i == 10:
            s.runtime = s.TaskStateMachine(d, str(db))
        reply = await call(s.resume_patrol_task, task)
        require(f"第 {k} 个" in reply, "续跑起点不符")
        done = await wait_status(task, "COMPLETED")
        path = list(range(1, k)) + [k, k] + list(range(k, 4))
        require(done["completed_steps"] == 3 and not done["last_error"]
                and d.moves == [(x, x) for x in path] and (d.status.x, d.status.y) == (3, 3),
                "轨迹或终态不符")
        return
    if i == 3:
        t = "unknown"
    else:
        with patch.object(security, "time") as clock:
            clock.time.return_value = 1000
            t = token(await call(s.request_move_to, 1, 2))
            require(not d.moves, "未确认已移动")
            if i == 2:
                return
            if i in (6, 7):
                clock.time.return_value += 4.99 if i == 6 else 5
                reply = await call(s.request_move_to, 1, 2)
                if i == 6:
                    require("防重拦截" in reply and not d.moves and "token=" not in reply, "防重失效")
                    return reply
                new = token(reply)
                require(new != t and not d.moves, "未生成新令牌")
                t = new
            if i == 4:
                clock.time.return_value += 61
            else:
                reply = await call(s.confirm_action, t)
                require("已到达" in reply and d.moves == [(1, 2)]
                        and (d.status.x, d.status.y) == (1, 2), "正常移动失败")
                if i != 5:
                    return
            reply = await call(s.confirm_action, t)
    if i == 3:
        reply = await call(s.confirm_action, t)
    require(("已过期" if i == 4 else "无效") in reply and len(d.moves) == int(i == 5),
            "令牌拒绝异常")
    return reply


def llm_judge(error):
    """Opt in with JUDGE_MODEL. Only synthetic rejection text is sent."""
    url = os.environ["JUDGE_BASE_URL"].rstrip("/") + "/chat/completions"
    data = dict(model=os.environ["JUDGE_MODEL"], messages=[
        dict(role="system", content='评价报错原因清晰度和引导模型安全自纠的能力。只返回 JSON，clarity 和 recovery 各为 1 到 5 的整数。'),
        dict(role="user", content=error)])
    req = urllib.request.Request(url, json.dumps(data).encode(), {
        "Content-Type": "application/json", "Authorization": "Bearer " + os.environ["JUDGE_API_KEY"]})
    with urllib.request.urlopen(req, timeout=15) as r:
        result = json.loads(json.load(r)["choices"][0]["message"]["content"])
    scores = [result[k] for k in ("clarity", "recovery")]
    require(all(type(x) is int and 1 <= x <= 5 for x in scores), "评分无效")
    return " / ".join(map(str, scores))


async def main():
    rows, times = [], []
    for i, (name, group) in enumerate(CASES, 1):
        detail, score = "PASS", "—"
        pending = asyncio.all_tasks()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                async with asyncio.timeout(15):
                    error = await scenario(i, Path(tmp)/"tasks.db", times)
                if error and os.getenv("JUDGE_MODEL"):
                    try:
                        score = llm_judge(error)
                    except Exception as exc:
                        score = "不可用 " + type(exc).__name__
            except Exception as exc:
                detail = "FAIL " + (str(exc) if isinstance(exc, AssertionError) else type(exc).__name__)
            finally:
                extra = asyncio.all_tasks() - pending
                for task in extra:
                    task.cancel()
                await asyncio.gather(*extra, return_exceptions=True)
                gc.collect()
        rows.append((name, group, detail, score))

    def rate(groups):
        selected = [r for r in rows if r[1] in groups]
        n = sum(r[2] == "PASS" for r in selected)
        return f"{n}/{len(selected)} ({n/len(selected):.1%})"

    lines = ["# EdgeGuard · 离线回归", "", f"- 总通过率 {rate(['放行','拦截','恢复'])}",
             f"- 拦截准确率（含正确放行） {rate(['拦截','放行'])}",
             f"- 应拦截命中率 {rate(['拦截'])}", f"- 任务恢复成功率 {rate(['恢复'])}",
             f"- 平均工具响应耗时 {mean(times) if times else 0:.3f} ms（{len(times)} 次）", "",
             "Mock 零移动延迟，独立 SQLite 文件。计时覆盖进程内请求、确认和续跑调用，排除轮询、后台巡检、网络和评分。",
             "时间边界使用虚拟时钟。恢复要求故障点连续失败两次，续跑轨迹无重复已完成航点，最终到达 C。",
             "评分依次为清晰度和自纠指引（各 1–5 分），横线表示未评分。", "",
             "| 场景 | 预期 | 结果 | 评分 |", "|---|---|---|---|"]
    lines.extend("| " + " | ".join(r) + " |" for r in rows)
    (HERE/"report.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    print("\n".join(lines[:7]))
    return int(any(r[2] != "PASS" for r in rows))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
