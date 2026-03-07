"""
语音片段接口 - SPEC Section 5.1
GET /api/v1/segments
"""

from typing import Optional
from fastapi import APIRouter, Request, Query

router = APIRouter()


@router.get("/segments")
async def get_segments(
    request: Request,
    user_id: Optional[str] = Query(None, description="用户ID"),
    from_time: Optional[str] = Query(None, alias="from", description="开始时间"),
    to_time: Optional[str] = Query(None, alias="to", description="结束时间"),
    limit: int = Query(50, ge=1, le=500),
):
    """查询语音片段"""
    db = request.app.state.ctx["db"]
    segments = db.get_recent_segments(
        limit=limit,
        user_id=user_id,
        from_time=from_time,
        to_time=to_time,
    )
    return {"total": len(segments), "data": segments}
