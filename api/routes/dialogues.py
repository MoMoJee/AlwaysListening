"""
对话查询接口 - SPEC Section 5.1
GET /api/v1/dialogues
GET /api/v1/dialogues/{group_id}/context
"""

import json
from typing import Optional
from fastapi import APIRouter, Request, Query, HTTPException

router = APIRouter()


@router.get("/dialogues")
async def get_dialogues(
    request: Request,
    group_id: Optional[str] = Query(None, description="对话组ID"),
    user_id: Optional[str] = Query(None, description="用户ID"),
    from_time: Optional[str] = Query(None, alias="from", description="开始时间"),
    to_time: Optional[str] = Query(None, alias="to", description="结束时间"),
    limit: int = Query(50, ge=1, le=500),
):
    """查询对话记录"""
    db = request.app.state.ctx["db"]

    # 单个对话组查询
    if group_id:
        group = db.get_dialogue_group(group_id)
        if not group:
            return {"total": 0, "data": []}
        _parse_json_fields(group)
        return {"total": 1, "data": [group]}

    # 获取所有活跃对话组
    groups = db.get_active_dialogue_groups()

    # 按用户筛选
    if user_id:
        groups = [
            g for g in groups
            if user_id in (json.loads(g["participants"])
                           if isinstance(g["participants"], str)
                           else g["participants"])
        ]

    for g in groups:
        _parse_json_fields(g)

    return {"total": len(groups), "data": groups[:limit]}


def _parse_json_fields(group: dict):
    """解析对话组中的 JSON 字段"""
    if isinstance(group.get("participants"), str):
        try:
            group["participants"] = json.loads(group["participants"])
        except (json.JSONDecodeError, TypeError):
            group["participants"] = []


@router.get("/dialogues/{group_id}/context")
async def get_dialogue_context(
    request: Request,
    group_id: str,
    limit: int = Query(100, ge=1, le=1000),
):
    """查询指定对话组的完整对话上下文（供外部 AI 助手获取上下文使用）"""
    db = request.app.state.ctx["db"]

    group = db.get_dialogue_group(group_id)
    if not group:
        raise HTTPException(status_code=404, detail=f"对话组 {group_id} 不存在")

    _parse_json_fields(group)

    segments = db.get_segments_by_group(group_id, limit=limit)
    context = [
        {
            "segment_id": s.get("segment_id"),
            "speaker_id": s.get("speaker_id"),
            "transcript": s.get("transcript"),
            "start_time": s.get("start_time"),
            "end_time": s.get("end_time"),
            "is_duplicate": s.get("is_duplicate", 0),
        }
        for s in segments
    ]

    return {
        "group_id": group_id,
        "participants": group.get("participants", []),
        "status": group.get("status"),
        "total": len(context),
        "context": context,
    }
