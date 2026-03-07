"""
用户注册接口 - SPEC Section 5.1
POST /api/v1/users
PUT  /api/v1/users/{user_id}/voiceprint
POST /api/v1/ai-assistants
"""

import os
import uuid
import shutil
from typing import Optional, List
from fastapi import APIRouter, Request, UploadFile, File, HTTPException
from pydantic import BaseModel

router = APIRouter()


# ============ 请求模型 ============

class CreateUserRequest(BaseModel):
    name: str
    type: str = "human"  # human | ai


class CreateAIAssistantRequest(BaseModel):
    name: str
    callback_url: str
    wake_rules: Optional[List[dict]] = None


# ============ 用户注册 ============

@router.post("/users")
async def create_user(request: Request, body: CreateUserRequest):
    """注册新用户"""
    db = request.app.state.ctx["db"]
    user_id = f"user_{uuid.uuid4().hex[:6]}"
    db.insert_user(
        user_id=user_id,
        name=body.name,
        user_type=body.type,
    )
    return {"user_id": user_id, "name": body.name, "type": body.type}


@router.get("/users")
async def list_users(request: Request):
    """列出所有注册用户"""
    db = request.app.state.ctx["db"]
    users = db.get_all_users()
    return {"total": len(users), "data": users}


# ============ 声纹上传 ============

@router.put("/users/{user_id}/voiceprint")
async def upload_voiceprint(
    request: Request,
    user_id: str,
    files: List[UploadFile] = File(..., description="声纹音频文件(WAV)"),
):
    """上传用户声纹音频文件"""
    db = request.app.state.ctx["db"]
    config = request.app.state.ctx["config"]

    user = db.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=f"用户 {user_id} 不存在")

    if not files:
        raise HTTPException(status_code=400, detail="请上传至少一个音频文件")

    # 保存声纹文件到 speaker_files 目录
    speaker_dir = config.get("speaker_id", "speaker_files_dir", "speaker_files")
    speaker_raw_dir = os.path.join(speaker_dir, "speaker_raw_files", user.get("name", user_id))
    os.makedirs(speaker_raw_dir, exist_ok=True)

    saved_paths = []
    for f in files:
        filename = f"{uuid.uuid4().hex[:8]}.wav"
        filepath = os.path.join(speaker_raw_dir, filename)
        with open(filepath, "wb") as out:
            shutil.copyfileobj(f.file, out)
        saved_paths.append(filepath)

    # 更新数据库标记声纹已注册
    db.update_user_voiceprint(user_id, features=[])

    return {
        "user_id": user_id,
        "voiceprint_enrolled": True,
        "files_saved": len(saved_paths),
    }


# ============ AI 助手注册 ============

@router.post("/ai-assistants")
async def create_ai_assistant(request: Request, body: CreateAIAssistantRequest):
    """注册 AI 助手"""
    db = request.app.state.ctx["db"]
    ai_id = f"ai_{uuid.uuid4().hex[:6]}"
    ai_config = {
        "callback_url": body.callback_url,
        "wake_rules": body.wake_rules or [],
    }
    db.insert_user(
        user_id=ai_id,
        name=body.name,
        user_type="ai",
        ai_config=ai_config,
    )
    return {"ai_id": ai_id, "name": body.name, "callback_url": body.callback_url}
