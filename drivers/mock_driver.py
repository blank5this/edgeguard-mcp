import asyncio
import random
from .base import RobotDriver, RobotStatus


class MockRobotDriver(RobotDriver):
    """纯 Python 机器人模拟器，内置故障注入（混沌测试）能力。"""

    def __init__(self, fault_rate: float = 0.0, move_delay: float = 0.5):
        self.status = RobotStatus(x=0.0, y=0.0, battery=100, state="IDLE")
        self.fault_rate = fault_rate
        self.move_delay = move_delay
        self._force_next_fail = False

    def trigger_next_failure(self) -> None:
        """测试辅助方法：强制下一次移动触发硬件异常。"""
        self._force_next_fail = True

    async def get_status(self) -> RobotStatus:
        return self.status.model_copy()

    async def move_to(self, x: float, y: float) -> str:
        if self.status.battery <= 10:
            self.status.state = "ERROR"
            raise RuntimeError("电量低于 10%，触发低电量安全保护，拒绝移动。")

        if self._force_next_fail or (self.fault_rate > 0 and random.random() < self.fault_rate):
            self._force_next_fail = False
            self.status.state = "ERROR"
            raise RuntimeError("模拟硬件故障：激光雷达受阻或通信超时，导航中断。")

        self.status.state = "MOVING"
        if self.move_delay > 0:
            await asyncio.sleep(self.move_delay)

        self.status.x = x
        self.status.y = y
        self.status.battery = max(0, self.status.battery - 5)
        self.status.state = "IDLE"
        return f"已到达目标坐标 ({x}, {y})，当前剩余电量 {self.status.battery}%。"

    async def emergency_stop(self) -> str:
        self.status.state = "IDLE"
        return "已触发紧急制动，机器人已安全停止。"
