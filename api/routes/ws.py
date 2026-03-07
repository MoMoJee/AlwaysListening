"""
WebSocket 实时推送 - SPEC Section 5.2
WS /api/v1/ws/state

推送内容:
- 新语音片段
- 状态变化
- AI 行为推荐
"""

import asyncio
import json
from typing import Set
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from utils.logger import logger

router = APIRouter()


class WebSocketManager:
    """管理所有 WebSocket 连接，广播事件"""

    def __init__(self):
        self._connections: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._connections.add(ws)
        logger.info(f"WebSocket 连接: 当前 {len(self._connections)} 个客户端")

    def disconnect(self, ws: WebSocket):
        self._connections.discard(ws)
        logger.info(f"WebSocket 断开: 当前 {len(self._connections)} 个客户端")

    async def broadcast(self, event_type: str, data: dict):
        """向所有连接广播事件"""
        if not self._connections:
            return

        message = json.dumps(
            {"type": event_type, "data": data},
            ensure_ascii=False,
            default=str,
        )

        dead = []
        for ws in self._connections:
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)

        for ws in dead:
            self._connections.discard(ws)

    @property
    def client_count(self) -> int:
        return len(self._connections)


# 全局 WebSocketManager 实例（由 main.py 中注入到 app_context）

@router.websocket("/ws/state")
async def ws_state(websocket: WebSocket):
    """WebSocket 端点: 实时推送系统状态变化"""
    ctx = websocket.app.state.ctx
    ws_manager: WebSocketManager = ctx.get("ws_manager")

    if ws_manager is None:
        await websocket.close(code=1011, reason="WebSocket manager not initialized")
        return

    await ws_manager.connect(websocket)
    try:
        while True:
            # 保持连接活跃，接收客户端心跳/ping
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        ws_manager.disconnect(websocket)
