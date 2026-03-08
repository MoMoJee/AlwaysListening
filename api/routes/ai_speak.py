"""
AI 助手说话注入接口
POST /api/v1/ai-speak

AI 助手处理完请求后，将回复文本注入系统：
- 写入 audio_segments 表（speaker_id = ai_id）
- 更新对话组活跃时间
- 刷新状态机用户状态
- WebSocket 广播新片段和状态变化
"""

import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel

router = APIRouter()


class AISpeakRequest(BaseModel):
    ai_id: str
    text: str
    group_id: Optional[str] = None
    target_users: List[str] = []


@router.post("/ai-speak")
async def ai_speak(request: Request, body: AISpeakRequest):
    """AI 助手将回复内容注入系统"""
    ctx = request.app.state.ctx
    db = ctx["db"]
    config = ctx["config"]
    state_machine = ctx.get("state_machine")
    ws_manager = ctx.get("ws_manager")

    # 验证 ai_id 存在
    ai_assistants = config.get_ai_assistants()
    valid_ids = {a["ai_id"] for a in ai_assistants}
    if body.ai_id not in valid_ids:
        raise HTTPException(status_code=404, detail=f"AI 助手 {body.ai_id} 不存在")

    if not body.text.strip():
        raise HTTPException(status_code=400, detail="text 不能为空")

    now_iso = datetime.now().isoformat()
    segment_id = f"seg_{uuid.uuid4().hex[:8]}"

    # 1. 写入 audio_segments
    db.insert_segment(
        segment_id=segment_id,
        start_time=now_iso,
        end_time=now_iso,
        duration_sec=0,
        audio_path="",
        transcript=body.text,
        speaker_id=body.ai_id,
        confidence=1.0,
    )

    # 写入 group_id
    if body.group_id:
        db.update_segment(segment_id, group_id=body.group_id)

    # 2. 更新对话组活跃时间
    if body.group_id:
        group = db.get_dialogue_group(body.group_id)
        if group:
            db.update_dialogue_group(body.group_id, last_active_at=now_iso)

    # 3. 通过状态机更新用户状态，并将 AI 加入对话组参与者列表
    if state_machine:
        from storage.models import UserState
        # 将 AI 加入对话组 participants（保证 AI 出现在参与者列表中）
        if body.group_id:
            state_machine._add_to_group(body.ai_id, body.group_id, now_iso)
        # AI → speaking
        state_machine._set_user_state(body.ai_id, UserState.SPEAKING, body.group_id, now_iso)
        # target_users → listening
        for user_id in body.target_users:
            state_machine._set_user_state(user_id, UserState.LISTENING, body.group_id, now_iso)

    # 4. WebSocket 广播
    if ws_manager:
        await ws_manager.broadcast("new_segment", {
            "segment_id": segment_id,
            "speaker_id": body.ai_id,
            "transcript": body.text,
            "start_time": now_iso,
            "is_ai_speak": True,
        })

        if state_machine:
            await ws_manager.broadcast("state_change", {
                "group_id": body.group_id,
                "speaker_id": body.ai_id,
                "speaker_state": "speaking",
                "user_states": state_machine.get_all_user_states(),
            })

    return {
        "segment_id": segment_id,
        "ai_id": body.ai_id,
        "group_id": body.group_id,
        "status": "injected",
    }
