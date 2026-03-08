"""
用户文字注入接口
POST /api/v1/user-speak

允许用户绕过语音转文字，直接输入文本内容：
- 验证 speaker_id 存在于注册用户表
- 写入 audio_segments 表
- 通过完整管线: 去重 → 意图识别 → 状态机 → AI 行为推荐
- WebSocket 广播新片段和状态变化
"""

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel

router = APIRouter()


class UserSpeakRequest(BaseModel):
    speaker_id: str
    text: str
    group_id: Optional[str] = None


@router.post("/user-speak")
async def user_speak(request: Request, body: UserSpeakRequest):
    """用户直接输入文本，走完整意图分析管线"""
    ctx = request.app.state.ctx
    db = ctx["db"]
    state_machine = ctx.get("state_machine")
    ws_manager = ctx.get("ws_manager")

    # 验证 speaker_id 是注册用户
    user = db.get_user(body.speaker_id)
    if not user:
        raise HTTPException(status_code=404, detail=f"用户 {body.speaker_id} 不存在")

    if not body.text.strip():
        raise HTTPException(status_code=400, detail="text 不能为空")

    now_iso = datetime.now().isoformat()
    segment_id = f"seg_{uuid.uuid4().hex[:8]}"

    # 构造 segment_info（模拟语音管线输出）
    segment_info = {
        "segment_id": segment_id,
        "wav_path": "",
        "start_time": now_iso,
        "end_time": now_iso,
        "duration_sec": 0,
        "transcript": body.text,
        "speaker_id": body.speaker_id,
        "speaker_confidence": 1.0,
    }

    # 1. 去重检查（必须在写入 DB 之前，否则 get_recent_segments 会返回刚插入的自身，导致 100% 重复误判）
    dedup = ctx.get("dedup")
    is_dup = False
    if dedup:
        recent = db.get_recent_segments(limit=10)
        if dedup.is_duplicate(body.text, body.speaker_id, now_iso, recent):
            is_dup = True
        elif not dedup.is_valid_text(body.text):
            return {
                "segment_id": segment_id,
                "speaker_id": body.speaker_id,
                "status": "invalid_text",
            }

    # 2. 写入数据库（所有片段都入库，重复的标记 is_duplicate）
    db.insert_segment(
        segment_id=segment_id,
        start_time=now_iso,
        end_time=now_iso,
        duration_sec=0,
        audio_path="",
        transcript=body.text,
        speaker_id=body.speaker_id,
        confidence=1.0,
    )
    if is_dup:
        db.update_segment(segment_id, is_duplicate=1)
    if body.group_id:
        db.update_segment(segment_id, group_id=body.group_id)

    # 3. WebSocket 广播新片段
    if ws_manager:
        await ws_manager.broadcast("new_segment", {
            "segment_id": segment_id,
            "speaker_id": body.speaker_id,
            "transcript": body.text,
            "start_time": now_iso,
            "is_user_speak": True,
        })

    # 重复片段仅入库，不进入后续意图分析
    if is_dup:
        return {
            "segment_id": segment_id,
            "speaker_id": body.speaker_id,
            "status": "duplicate",
        }

    # 4. 意图识别
    intent_engine = ctx.get("intent_engine")
    intent_result = None
    if intent_engine:
        intent_result = intent_engine.analyze(segment_info)

        # 推送意图调试信息
        debug_info = intent_engine._last_debug
        if debug_info and ws_manager:
            await ws_manager.broadcast("intent_debug", {
                "segment_id": segment_id,
                "speaker_id": body.speaker_id,
                "transcript": body.text,
                "messages": debug_info["messages"],
                "response": debug_info["response"],
                "model_key": debug_info["model_key"],
                "parsed": intent_result.model_dump() if intent_result else None,
                "timestamp": now_iso,
            })

    # 5. 状态机处理
    state_result = None
    if intent_result and state_machine:
        intent_dict = intent_result.model_dump()
        state_result = state_machine.process(segment_info, intent_dict)

        if state_result and ws_manager:
            await ws_manager.broadcast("state_change", {
                "group_id": state_result.get("group_id"),
                "speaker_id": body.speaker_id,
                "speaker_state": state_result.get("speaker_state"),
                "user_states": state_machine.get_all_user_states(),
            })

    # 6. AI 行为推荐
    ai_recommender = ctx.get("ai_recommender")
    respond_actions = []
    if state_result and ai_recommender:
        actions = ai_recommender.evaluate(state_result)
        respond_actions = [a for a in actions if a.get("action") == "respond"]
        if respond_actions and ws_manager:
            await ws_manager.broadcast("ai_action", {
                "actions": respond_actions,
                "trigger_transcript": body.text,
            })

    return {
        "segment_id": segment_id,
        "speaker_id": body.speaker_id,
        "group_id": state_result.get("group_id") if state_result else body.group_id,
        "intent": intent_result.model_dump() if intent_result else None,
        "ai_actions": respond_actions,
        "status": "processed",
    }
