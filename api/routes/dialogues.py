"""
对话查询接口 - SPEC Section 5.1
GET /api/v1/dialogues
"""

import json
from typing import Optional
from fastapi import APIRouter, Request, Query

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
