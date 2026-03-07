"""
Webhook 回调管理 - SPEC Section 5.3
提供 Webhook 测试端点（接收 AI 回调）
"""

from fastapi import APIRouter, Request
from utils.logger import logger

router = APIRouter()


@router.post("/webhook/test")
async def webhook_test(request: Request):
    """用于测试的 Webhook 接收端点"""
    body = await request.json()
    ai_id = body.get("ai_id", "unknown")
    trigger = body.get("trigger_segment", {})
    transcript = trigger.get("transcript", "")

    logger.info(
        f"Webhook 测试接收: ai_id={ai_id}, "
        f"transcript='{transcript[:50]}'"
    )

    return {"status": "received", "ai_id": ai_id}
