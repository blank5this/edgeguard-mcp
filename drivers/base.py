from abc import ABC, abstractmethod
from pydantic import BaseModel, Field


class RobotStatus(BaseModel):
    x: float = 0.0
    y: float = 0.0
    battery: int = Field(default=100, ge=0, le=100)
    state: str = "IDLE"  # IDLE, MOVING, PAUSED, ERROR, CHARGING


class Waypoint(BaseModel):
    name: str
    x: float
    y: float


class RobotDriver(ABC):
    """硬件语义抽象接口：将底层硬件/仿真驱动与上层 Agent 运行时解耦。"""

    @abstractmethod
    async def get_status(self) -> RobotStatus:
        """获取机器人当前位置、电量和状态。"""
        raise NotImplementedError

    @abstractmethod
    async def move_to(self, x: float, y: float) -> str:
        """移动至指定二维坐标。"""
        raise NotImplementedError

    @abstractmethod
    async def emergency_stop(self) -> str:
        """紧急制动。"""
        raise NotImplementedError
