"""
数据模型定义 - 基于 Pydantic
对应 VoiceIntentSystem-SPEC Section 3 的所有数据结构
"""

from datetime import datetime
from typing import List, Optional
from enum import Enum
from pydantic import BaseModel, Field


# ============ 枚举类型 ============

class UserType(str, Enum):
    HUMAN = "human"
    AI = "ai"


class UserState(str, Enum):
    SPEAKING = "speaking"
    LISTENING = "listening"
    SILENT = "silent"
    INACTIVE = "inactive"


class DialogueStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    ENDED = "ended"


class AIActionType(str, Enum):
    RESPOND = "respond"
    KEEP_LISTENING = "keep_listening"
    IGNORE = "ignore"


class IntentType(str, Enum):
    QUESTION = "question"
    STATEMENT = "statement"
    GREETING = "greeting"
    COMMAND = "command"
    AMBIENT = "ambient"


# ============ 数据模型 ============

class RegisteredUser(BaseModel):
    """注册用户 (SPEC 3.1)"""
    user_id: str
    name: str
    type: UserType = UserType.HUMAN
    voiceprint_enrolled: bool = False
    voiceprint_features: Optional[List[float]] = None
    ai_config: Optional[dict] = None
    created_at: datetime = Field(default_factory=datetime.now)


class AudioSegment(BaseModel):
    """语音片段 (SPEC 3.2)"""
    segment_id: Optional[str] = None
    source_mic: str = "mic_001"
    start_time: datetime
    end_time: datetime
    duration_sec: float
    audio_path: str
    transcript: Optional[str] = None
    speaker_id: Optional[str] = None
    confidence: Optional[float] = None
    is_duplicate: bool = False
    created_at: datetime = Field(default_factory=datetime.now)


class DialogueGroup(BaseModel):
    """对话组 (SPEC 3.3)"""
    group_id: Optional[str] = None
    participants: List[str] = Field(default_factory=list)
    status: DialogueStatus = DialogueStatus.ACTIVE
    created_at: datetime = Field(default_factory=datetime.now)
    last_active_at: datetime = Field(default_factory=datetime.now)
    ended_at: Optional[datetime] = None


class UserStateRecord(BaseModel):
    """用户状态 (SPEC 3.4)"""
    user_id: str
    state: UserState = UserState.INACTIVE
    dialogue_groups: List[str] = Field(default_factory=list)
    last_spoke_at: Optional[datetime] = None
    updated_at: datetime = Field(default_factory=datetime.now)


class AIAction(BaseModel):
    """AI行为推荐 (SPEC 3.5)"""
    ai_id: str
    action: AIActionType = AIActionType.IGNORE
    target_users: List[str] = Field(default_factory=list)
    reason: str = ""
    suggested_response: Optional[str] = None
    confidence: float = 0.0
    trigger_segment_id: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.now)


class IntentResult(BaseModel):
    """意图识别结果 (LLM 输出)"""
    target_users: List[str] = Field(default_factory=list)
    intent_type: IntentType = IntentType.AMBIENT
    dialogue_effect: dict = Field(default_factory=dict)
    ai_call: List[str] = Field(default_factory=list)
    ai_call_confidence: str = "none"  # explicit | contextual | none
    reasoning: str = ""
    ai_silence_update: Optional[dict] = None  # {"ai_id": str, "action": "silence|resume"} or None
