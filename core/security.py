import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any


class RiskLevel(str, Enum):
    L0_READ_ONLY = "L0"
    L1_STANDARD = "L1"
    L2_HIGH_RISK = "L2"


@dataclass
class PendingAction:
    token: str
    action: str
    params: dict[str, Any]
    risk_level: RiskLevel
    created_at: float
    expires_at: float
    summary: str


class SecurityGuard:
    """
    安全与治理拦截层：
    1. L0-L2 风险分级与高危操作二次确认（HITL Token + TTL + 一次性消费）
    2. 基于 (tool_name + params_hash) 的滑动窗口防重/频控，防止 Agent 幻觉死循环
    """

    def __init__(self, confirm_ttl_sec: int = 60, dedup_window_sec: float = 5.0):
        self.confirm_ttl_sec = confirm_ttl_sec
        self.dedup_window_sec = dedup_window_sec
        self._pending: dict[str, PendingAction] = {}
        self._recent_calls: dict[str, float] = {}

    def _make_fingerprint(self, tool_name: str, params: dict[str, Any]) -> str:
        raw = json.dumps({"tool": tool_name, "params": params}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def check_idempotency(self, tool_name: str, params: dict[str, Any]) -> tuple[bool, str]:
        """检查短时间内是否发生完全相同的重复调用。"""
        now = time.time()
        fp = self._make_fingerprint(tool_name, params)
        last_ts = self._recent_calls.get(fp)
        if last_ts is not None and (now - last_ts) < self.dedup_window_sec:
            wait_sec = round(self.dedup_window_sec - (now - last_ts), 1)
            return (
                False,
                f"防重拦截：{tool_name} 在 {self.dedup_window_sec}s 内已下发过相同参数指令，"
                f"请勿重复调用，建议等待 {wait_sec}s 后再查询状态或重试。",
            )
        self._recent_calls[fp] = now
        return True, ""

    def create_confirmation(
        self,
        action: str,
        params: dict[str, Any],
        summary: str,
        risk_level: RiskLevel = RiskLevel.L2_HIGH_RISK,
    ) -> PendingAction:
        now = time.time()
        token = uuid.uuid4().hex[:8]
        item = PendingAction(
            token=token,
            action=action,
            params=params,
            risk_level=risk_level,
            created_at=now,
            expires_at=now + self.confirm_ttl_sec,
            summary=summary,
        )
        self._pending[token] = item
        return item

    def consume_confirmation(self, token: str) -> tuple[PendingAction | None, str]:
        item = self._pending.pop(token, None)
        if item is None:
            return None, "确认失败：无效的 confirm_token，或该指令已被消费。"
        if time.time() > item.expires_at:
            return None, "确认失败：confirm_token 已过期，请重新发起指令请求。"
        return item, ""
