"""
注册用户 patterns 配置接口
GET   /api/v1/user-patterns            — 列出所有注册用户及其 patterns（DB + YAML 合并）
GET   /api/v1/user-patterns/{user_id}  — 获取单个用户的 patterns 配置
PATCH /api/v1/user-patterns/{user_id}  — 修改 patterns/description，写入 users.yaml 并热重载

patterns 作用: 告知意图识别 LLM，ASR 可能将某用户名字识别为哪些近音/同音形式，
             帮助 LLM 在对话中更准确地判断 target_users。
"""

import yaml
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel

router = APIRouter()


class UserPatternPatch(BaseModel):
    patterns: Optional[List[str]] = None
    description: Optional[str] = None


def _load_users_yaml(config_dir: Path) -> dict:
    """加载 users.yaml，返回原始 YAML 数据"""
    path = config_dir / "users.yaml"
    if not path.exists():
        return {"registered_users": []}
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {"registered_users": []}


def _save_users_yaml(config_dir: Path, data: dict):
    """写回 users.yaml（保留 Unicode 字符）"""
    path = config_dir / "users.yaml"
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, sort_keys=False, default_flow_style=False)


@router.get("/user-patterns")
async def list_user_patterns(request: Request):
    """列出所有注册用户及其 patterns（DB 用户列表 + YAML patterns 合并）"""
    ctx = request.app.state.ctx
    db = ctx["db"]
    config = ctx["config"]

    db_users = db.get_all_users()
    yaml_configs = {u["user_id"]: u for u in config.get_registered_users_config()}

    data = []
    for u in db_users:
        uid = u["user_id"]
        cfg = yaml_configs.get(uid, {})
        data.append({
            "user_id": uid,
            "name": u["name"],
            "type": u.get("type", "human"),
            "voiceprint_enrolled": bool(u.get("voiceprint_enrolled", 0)),
            "patterns": cfg.get("patterns", []),
            "description": cfg.get("description", ""),
        })

    return {"total": len(data), "data": data}


@router.get("/user-patterns/{user_id}")
async def get_user_patterns(request: Request, user_id: str):
    """获取单个用户的完整 patterns 配置"""
    ctx = request.app.state.ctx
    db = ctx["db"]
    config = ctx["config"]

    user = db.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=f"用户 {user_id} 不存在")

    yaml_configs = {u["user_id"]: u for u in config.get_registered_users_config()}
    cfg = yaml_configs.get(user_id, {})

    return {
        "user_id": user_id,
        "name": user["name"],
        "type": user.get("type", "human"),
        "voiceprint_enrolled": bool(user.get("voiceprint_enrolled", 0)),
        "patterns": cfg.get("patterns", []),
        "description": cfg.get("description", ""),
    }


@router.patch("/user-patterns/{user_id}")
async def patch_user_patterns(request: Request, user_id: str, body: UserPatternPatch):
    """
    修改用户的 patterns 和/或 description，写入 users.yaml 并立即热重载。

    只传入需要修改的字段，其余字段保持不变。
    """
    ctx = request.app.state.ctx
    db = ctx["db"]
    config = ctx["config"]

    user = db.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail=f"用户 {user_id} 不存在")

    if body.patterns is None and body.description is None:
        raise HTTPException(status_code=400, detail="没有提供任何可修改的字段（patterns 或 description）")

    # 读取当前 YAML（忽略 ConfigLoader 缓存，直接读文件保留注释外格式）
    config_dir = config.config_dir
    yaml_data = _load_users_yaml(config_dir)
    users_list = yaml_data.get("registered_users") or []

    # 找到或创建该用户条目（显式声明为宽松类型，允许 patterns 为 list）
    user_entry: dict = next((u for u in users_list if u.get("user_id") == user_id), None)  # type: ignore[assignment]
    if user_entry is None:
        user_entry = {"user_id": user_id}
        users_list.append(user_entry)

    updated_fields = []
    if body.patterns is not None:
        user_entry["patterns"] = body.patterns
        updated_fields.append("patterns")
    if body.description is not None:
        user_entry["description"] = body.description
        updated_fields.append("description")

    yaml_data["registered_users"] = users_list
    _save_users_yaml(config_dir, yaml_data)

    # 立即热重载，让意图引擎下次分析时使用新配置
    config.reload_registered_users()

    return {
        "user_id": user_id,
        "updated": updated_fields,
        "config": {
            "user_id": user_id,
            "name": user["name"],
            "patterns": user_entry.get("patterns", []),
            "description": user_entry.get("description", ""),
        },
    }
