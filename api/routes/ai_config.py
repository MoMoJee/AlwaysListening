"""
AI 助手配置管理接口
GET   /api/v1/ai-assistants            列出所有 AI 助手配置
GET   /api/v1/ai-assistants/{ai_id}    获取指定 AI 助手配置
PATCH /api/v1/ai-assistants/{ai_id}    修改允许的字段并热重载

可修改字段:
  callback_url, persona, capabilities, implicit_trigger_rules
  wake_rules_explicit_patterns (快捷字段，修改显式唤醒词)

禁止修改: ai_id, name (已有身份绑定)
"""

import yaml
from typing import Optional, List

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel

router = APIRouter()


class AIAssistantPatch(BaseModel):
    """允许修改的字段（全部可选，仅传入的字段会被更新）"""
    callback_url: Optional[str] = None
    persona: Optional[str] = None
    capabilities: Optional[List[str]] = None
    implicit_trigger_rules: Optional[List[str]] = None
    wake_rules_explicit_patterns: Optional[List[str]] = None  # 快捷修改显式唤醒词


def _load_yaml(path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _save_yaml(path, data: dict):
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)


@router.get("/ai-assistants")
async def list_ai_assistants(request: Request):
    """列出所有 AI 助手配置（从内存读取，反映热重载后的最新状态）"""
    config = request.app.state.ctx["config"]
    assistants = config.get_ai_assistants()
    return {"total": len(assistants), "data": assistants}


@router.get("/ai-assistants/{ai_id}")
async def get_ai_assistant(request: Request, ai_id: str):
    """获取指定 AI 助手的完整配置"""
    config = request.app.state.ctx["config"]
    for a in config.get_ai_assistants():
        if a.get("ai_id") == ai_id:
            return a
    raise HTTPException(status_code=404, detail=f"AI 助手 {ai_id} 不存在")


@router.patch("/ai-assistants/{ai_id}")
async def patch_ai_assistant(request: Request, ai_id: str, body: AIAssistantPatch):
    """
    修改 AI 助手配置的允许字段，写入 ai_assistants.yaml 并即时热重载。
    意图引擎在下次分析时将自动使用更新后的配置。
    """
    config = request.app.state.ctx["config"]
    yaml_path = config.config_dir / "ai_assistants.yaml"

    # 读取当前 YAML 文件（以保留注释结构，重新写入时用 pyyaml 简单重写）
    data = _load_yaml(yaml_path)
    assistants = data.get("ai_assistants", [])

    target = None
    for a in assistants:
        if a.get("ai_id") == ai_id:
            target = a
            break

    if target is None:
        raise HTTPException(status_code=404, detail=f"AI 助手 {ai_id} 不存在")

    # 应用变更
    updated_fields = []
    patch = body.model_dump(exclude_none=True)

    if "callback_url" in patch:
        target["callback_url"] = patch["callback_url"]
        updated_fields.append("callback_url")

    if "persona" in patch:
        target["persona"] = patch["persona"]
        updated_fields.append("persona")

    if "capabilities" in patch:
        target["capabilities"] = patch["capabilities"]
        updated_fields.append("capabilities")

    if "implicit_trigger_rules" in patch:
        target["implicit_trigger_rules"] = patch["implicit_trigger_rules"]
        updated_fields.append("implicit_trigger_rules")

    if "wake_rules_explicit_patterns" in patch:
        # 找到 explicit 类型的 wake_rule，更新其 patterns
        rules = target.setdefault("wake_rules", [])
        explicit_rule = next((r for r in rules if r.get("type") == "explicit"), None)
        if explicit_rule:
            explicit_rule["patterns"] = patch["wake_rules_explicit_patterns"]
        else:
            rules.insert(0, {"type": "explicit", "patterns": patch["wake_rules_explicit_patterns"]})
        updated_fields.append("wake_rules.explicit.patterns")

    if not updated_fields:
        return {"ai_id": ai_id, "updated": [], "message": "无字段被修改"}

    # 写回 YAML 文件
    _save_yaml(yaml_path, data)

    # 立即热重载（IntentEngine 在下次 analyze() 时也会自动检测 mtime 并重载）
    config.reload_ai_assistants()

    return {
        "ai_id": ai_id,
        "updated": updated_fields,
        "config": target,
    }
