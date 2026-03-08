"""
FastAPI 主服务 - Phase 6
挂载所有路由，提供 REST API + WebSocket
"""
import os

from fastapi import FastAPI
from starlette.responses import FileResponse

from api.routes.dialogues import router as dialogues_router
from api.routes.segments import router as segments_router
from api.routes.state import router as state_router
from api.routes.users import router as users_router
from api.routes.ws import router as ws_router
from api.routes.ai_speak import router as ai_speak_router
from api.routes.user_speak import router as user_speak_router
from api.routes.ai_config import router as ai_config_router
from api.routes.user_config import router as user_config_router
from api.webhooks import router as webhooks_router


def create_app(app_context: dict) -> FastAPI:
    """
    创建 FastAPI 应用实例

    Args:
        app_context: 共享上下文，包含:
            - db: Database 实例
            - config: ConfigLoader 实例
            - state_machine: StateMachine 实例
            - ai_recommender: AIActionRecommender 实例
            - ws_manager: WebSocketManager 实例
    """
    app = FastAPI(
        title="VoiceIntentSystem API",
        description="语音意图识别系统 REST API + WebSocket",
        version="1.0.0",
    )

    # 将上下文存入 app.state
    app.state.ctx = app_context

    # 挂载路由
    app.include_router(dialogues_router, prefix="/api/v1", tags=["dialogues"])
    app.include_router(segments_router, prefix="/api/v1", tags=["segments"])
    app.include_router(state_router, prefix="/api/v1", tags=["state"])
    app.include_router(users_router, prefix="/api/v1", tags=["users"])
    app.include_router(ws_router, prefix="/api/v1", tags=["websocket"])
    app.include_router(ai_speak_router, prefix="/api/v1", tags=["ai-speak"])
    app.include_router(user_speak_router, prefix="/api/v1", tags=["user-speak"])
    app.include_router(ai_config_router, prefix="/api/v1", tags=["ai-config"])
    app.include_router(user_config_router, prefix="/api/v1", tags=["user-config"])
    app.include_router(webhooks_router, prefix="/api/v1", tags=["webhooks"])

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    # 管理仪表盘
    _dashboard_path = os.path.join(os.path.dirname(__file__), "dashboard.html")

    @app.get("/")
    @app.get("/dashboard")
    async def dashboard():
        return FileResponse(_dashboard_path, media_type="text/html")

    return app
