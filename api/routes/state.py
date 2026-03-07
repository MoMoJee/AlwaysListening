"""
状态查询接口 - SPEC Section 5.1
GET /api/v1/state
"""

import json
from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/state")
async def get_state(request: Request):
    """获取当前系统状态（对话组 + 用户状态 + AI行为推荐）"""
    ctx = request.app.state.ctx
    db = ctx["db"]
    state_machine = ctx.get("state_machine")

    # 对话组
    if state_machine:
        dialogue_groups = [
            {"group_id": gid, **g}
            for gid, g in state_machine.get_active_groups().items()
        ]
        user_states = state_machine.get_all_user_states()
    else:
        dialogue_groups = db.get_active_dialogue_groups()
        for g in dialogue_groups:
            if isinstance(g.get("participants"), str):
                try:
                    g["participants"] = json.loads(g["participants"])
                except (json.JSONDecodeError, TypeError):
                    g["participants"] = []
        raw_states = db.get_all_user_states()
        user_states = {}
        for s in raw_states:
            uid = s["user_id"]
            dg = s.get("dialogue_groups", "[]")
            if isinstance(dg, str):
                try:
                    dg = json.loads(dg)
                except (json.JSONDecodeError, TypeError):
                    dg = []
            user_states[uid] = {
                "state": s.get("state"),
                "dialogue_groups": dg,
                "last_spoke_at": s.get("last_spoke_at"),
            }

    # 最近 AI 行为推荐（附带触发文本）
    ai_actions = db.get_recent_ai_actions(limit=10)
    for a in ai_actions:
        if isinstance(a.get("target_users"), str):
            try:
                a["target_users"] = json.loads(a["target_users"])
            except (json.JSONDecodeError, TypeError):
                a["target_users"] = []
        # 关联触发片段的文本内容
        seg_id = a.get("trigger_segment_id")
        if seg_id:
            seg = db.get_segment(seg_id)
            a["trigger_transcript"] = seg.get("transcript", "") if seg else ""
        else:
            a["trigger_transcript"] = ""

    # 最近语音片段（附带概览）
    recent_segments = db.get_recent_segments(limit=10)

    return {
        "dialogue_groups": dialogue_groups,
        "user_states": user_states,
        "ai_actions": ai_actions,
        "recent_segments": [
            {
                "segment_id": s.get("segment_id"),
                "speaker_id": s.get("speaker_id"),
                "transcript": s.get("transcript"),
                "start_time": s.get("start_time"),
                "is_duplicate": s.get("is_duplicate", 0),
            }
            for s in recent_segments
        ],
    }
