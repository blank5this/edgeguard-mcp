from .base import RobotDriver, RobotStatus


class Ros2BridgeDriver(RobotDriver):
    """
    ROS 2 (Docker) 驱动适配器占位实现。
    后续可通过 rosbridge_suite (WebSocket, 默认 ws://localhost:9090)
    或 rclpy 订阅 /odom、发布 /cmd_vel 与 Nav2 Action，实现无缝替换 MockRobotDriver。
    """

    def __init__(self, bridge_url: str = "ws://localhost:9090"):
        self.bridge_url = bridge_url

    async def get_status(self) -> RobotStatus:
        raise NotImplementedError("请先启动 ROS 2 Docker 容器并接入 rosbridge WebSocket 客户端。")

    async def move_to(self, x: float, y: float) -> str:
        raise NotImplementedError("请先接入 Nav2 NavigateToPose Action。")

    async def emergency_stop(self) -> str:
        raise NotImplementedError("请先向 /cmd_vel 发布零速度 Twist 消息。")
