# VoiceIntentSystem API 文档

**Base URL**: `http://localhost:8000`  
**协议**: HTTP REST + WebSocket  
**数据格式**: JSON (Content-Type: application/json)

---

## 目录

- [健康检查](#健康检查)
- [语音片段](#语音片段)
- [对话管理](#对话管理)
- [系统状态](#系统状态)
- [用户管理](#用户管理)
- [AI 助手配置管理](#ai-助手配置管理)
- [用户 patterns 配置](#用户-patterns-配置)
- [AI 助手说话注入](#ai-助手说话注入)
- [用户文字输入](#用户文字输入)
- [Webhook](#webhook)
- [WebSocket 实时推送](#websocket-实时推送)
- [Dashboard](#dashboard)

---

## 健康检查

### GET /health

检查系统是否运行中。

**响应:**
```json
{
  "status": "ok"
}
```

---

## 语音片段

### GET /api/v1/segments

查询语音片段记录。

**查询参数:**

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| user_id | string | 否 | - | 按用户ID过滤 |
| from | string | 否 | - | 开始时间 (ISO 8601) |
| to | string | 否 | - | 结束时间 (ISO 8601) |
| limit | int | 否 | 50 | 返回数量 (1-500) |

**响应:**
```json
{
  "total": 3,
  "data": [
    {
      "segment_id": "seg_1a2b3c4d",
      "source_mic": "mic_001",
      "start_time": "2025-03-08T10:30:00",
      "end_time": "2025-03-08T10:30:05",
      "duration_sec": 5.2,
      "audio_path": "/recordings/record_0.wav",
      "transcript": "你好，今天天气怎么样",
      "speaker_id": "张浩然",
      "confidence": 0.92,
      "is_duplicate": 0,
      "group_id": "grp_abc123",
      "created_at": "2025-03-08T10:30:05"
    }
  ]
}
```

---

## 对话管理

### GET /api/v1/dialogues

查询对话组列表。

**查询参数:**

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| group_id | string | 否 | - | 指定对话组ID |
| user_id | string | 否 | - | 按参与者过滤 |
| from | string | 否 | - | 开始时间 |
| to | string | 否 | - | 结束时间 |
| limit | int | 否 | 50 | 返回数量 (1-500) |

**响应:**
```json
{
  "total": 1,
  "data": [
    {
      "group_id": "grp_abc123",
      "participants": ["张浩然", "李嘉梁"],
      "status": "active",
      "created_at": "2025-03-08T10:30:00",
      "last_active_at": "2025-03-08T10:35:00",
      "ended_at": null
    }
  ]
}
```

### GET /api/v1/dialogues/{group_id}/context

查询指定对话组的完整对话上下文。供外部 AI 助手获取对话历史使用。

**路径参数:**

| 参数 | 类型 | 说明 |
|------|------|------|
| group_id | string | 对话组ID |

**查询参数:**

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| limit | int | 否 | 100 | 返回数量 (1-1000) |

**响应:**
```json
{
  "group_id": "grp_abc123",
  "participants": ["张浩然", "李嘉梁"],
  "status": "active",
  "total": 5,
  "context": [
    {
      "segment_id": "seg_1a2b3c4d",
      "speaker_id": "张浩然",
      "transcript": "笨笨虾，这段代码有什么问题？",
      "start_time": "2025-03-08T10:30:00",
      "end_time": "2025-03-08T10:30:05",
      "is_duplicate": 0
    }
  ]
}
```

**错误:**
- `404` - 对话组不存在

---

## 系统状态

### GET /api/v1/state

获取当前系统状态总览，包括活跃对话组、用户状态、AI 行为推荐。

**响应:**
```json
{
  "dialogue_groups": [
    {
      "group_id": "grp_abc123",
      "participants": ["张浩然", "李嘉梁"],
      "status": "active",
      "last_active_at": "2025-03-08T10:35:00"
    }
  ],
  "user_states": {
    "张浩然": {
      "state": "speaking",
      "dialogue_groups": ["grp_abc123"],
      "last_spoke_at": "2025-03-08T10:35:00"
    }
  },
  "ai_actions": [
    {
      "ai_id": "ai_001",
      "action": "respond",
      "target_users": ["张浩然"],
      "reason": "用户 张浩然 明确召唤 + question",
      "confidence": 0.95,
      "trigger_segment_id": "seg_1a2b3c4d",
      "trigger_transcript": "笨笨虾，这段代码有什么问题？",
      "created_at": "2025-03-08T10:35:01"
    }
  ],
  "recent_segments": [
    {
      "segment_id": "seg_1a2b3c4d",
      "speaker_id": "张浩然",
      "transcript": "笨笨虾，这段代码有什么问题？",
      "start_time": "2025-03-08T10:35:00",
      "is_duplicate": 0
    }
  ]
}
```

---

## 用户管理

### POST /api/v1/users

注册新用户。

**请求体:**
```json
{
  "name": "张浩然",
  "type": "human"
}
```

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| name | string | 是 | - | 用户名 |
| type | string | 否 | "human" | 类型: human / ai |

**响应:**
```json
{
  "user_id": "user_a1b2c3",
  "name": "张浩然",
  "type": "human"
}
```

### GET /api/v1/users

列出所有注册用户。

**响应:**
```json
{
  "total": 8,
  "data": [
    {
      "user_id": "张浩然",
      "name": "张浩然",
      "type": "human",
      "voiceprint_enrolled": 1,
      "voiceprint_features": "[]",
      "ai_config": null,
      "created_at": "2025-03-08T10:00:00"
    }
  ]
}
```

### PUT /api/v1/users/{user_id}/voiceprint

上传用户声纹音频文件。

**路径参数:**

| 参数 | 类型 | 说明 |
|------|------|------|
| user_id | string | 用户ID |

**请求体:** `multipart/form-data`

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| files | File[] | 是 | WAV 格式声纹音频文件 |

**响应:**
```json
{
  "user_id": "张浩然",
  "voiceprint_enrolled": true,
  "files_saved": 3
}
```

**错误:**
- `404` - 用户不存在
- `400` - 未上传音频文件

### POST /api/v1/ai-assistants

注册 AI 助手。

**请求体:**
```json
{
  "name": "笨笨虾",
  "callback_url": "http://localhost:8080/webhook/ai_001",
  "wake_rules": [
    {"type": "explicit", "patterns": ["笨笨虾", "小助手"]}
  ]
}
```

**响应:**
```json
{
  "ai_id": "ai_a1b2c3",
  "name": "笨笨虾",
  "callback_url": "http://localhost:8080/webhook/ai_001"
}
```

---

## AI 助手配置管理

支持热重载：修改配置后，意图引擎在下次分析时自动生效，**无需重启系统**。

### GET /api/v1/ai-assistants

列出所有 AI 助手配置（含最新热重载后的状态）。

**响应:**
```json
{
  "total": 1,
  "data": [
    {
      "ai_id": "ai_001",
      "name": "笨笨虾",
      "callback_url": "http://localhost:8080/webhook/ai_001",
      "persona": "技术向AI助手，擅长解答编程和技术问题",
      "capabilities": ["编程与代码调试", "语言翻译"],
      "implicit_trigger_rules": ["用户提出编程相关问题", "用户说了\"问问AI\""],
      "wake_rules": [...]
    }
  ]
}
```

### GET /api/v1/ai-assistants/{ai_id}

获取指定 AI 助手的完整配置。

**路径参数:**

| 参数 | 说明 |
|------|------|
| ai_id | AI 助手 ID |

**错误:** `404` - AI 助手不存在

### PATCH /api/v1/ai-assistants/{ai_id}

修改 AI 助手的允许字段，写入 `ai_assistants.yaml` 并**立即热重载**。

只传入需要修改的字段，其余字段保持不变。

**路径参数:**

| 参数 | 说明 |
|------|------|
| ai_id | AI 助手 ID |

**请求体（所有字段均为可选）:**
```json
{
  "callback_url": "http://new-server:8080/webhook/ai_001",
  "persona": "技术向AI助手，擅长解答编程和技术问题，语言风格友好",
  "capabilities": [
    "编程与代码调试（Python、JavaScript 等）",
    "知识问答与信息检索"
  ],
  "implicit_trigger_rules": [
    "用户提出编程、技术相关问题",
    "用户说了\"问问AI\"、\"AI怎么看\"等表达",
    "对话组中只有说话人和AI，说话人发出任何问题"
  ],
  "wake_rules_explicit_patterns": ["小助手", "笨笨虾", "AI君"]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| callback_url | string | Webhook 回调地址 |
| persona | string | AI 人设描述，放入意图识别 prompt |
| capabilities | string[] | 能力范围列表，用于隐式触发判断 |
| implicit_trigger_rules | string[] | 隐式触发规则列表（满足任一即触发） |
| wake_rules_explicit_patterns | string[] | 显式唤醒词列表（快捷修改） |

**禁止修改:** `ai_id`（身份标识）、`name`（用于语音识别匹配）

**响应:**
```json
{
  "ai_id": "ai_001",
  "updated": ["persona", "capabilities", "implicit_trigger_rules"],
  "config": {
    "ai_id": "ai_001",
    "name": "笨笨虾",
    "persona": "更新后的人设...",
    "capabilities": ["..."],
    "implicit_trigger_rules": ["..."]
  }
}
```

**错误:** `404` - AI 助手不存在

---

## 用户 patterns 配置

解决语音识别（ASR）对人名的误识别问题。为每位注册用户配置 **ASR 别名**（patterns），系统将这些别名注入意图识别 LLM 的 Prompt，使 LLM 能在对话中更准确地推断 `target_users`。

支持热重载：PATCH 后意图引擎在下次分析时自动使用新配置，无需重启。

### GET /api/v1/user-patterns

列出所有注册用户及其 patterns 配置（DB 用户列表 + YAML patterns 合并）。

**响应:**
```json
{
  "total": 2,
  "data": [
    {
      "user_id": "xiaoming",
      "name": "小明",
      "type": "human",
      "voiceprint_enrolled": true,
      "patterns": ["小敏", "肖明", "小名", "晓明"],
      "description": "团队技术负责人"
    },
    {
      "user_id": "xiaohua",
      "name": "小花",
      "type": "human",
      "voiceprint_enrolled": false,
      "patterns": [],
      "description": ""
    }
  ]
}
```

### GET /api/v1/user-patterns/{user_id}

获取单个用户的完整 patterns 配置。

**路径参数:**

| 参数 | 说明 |
|------|------|
| user_id | 注册用户 ID |

**错误:** `404` - 用户不存在

### PATCH /api/v1/user-patterns/{user_id}

修改用户的 ASR 别名和/或描述，写入 `config/users.yaml` 并**立即热重载**。

只传入需要修改的字段，其余字段保持不变。

**路径参数:**

| 参数 | 说明 |
|------|------|
| user_id | 注册用户 ID |

**请求体（所有字段均为可选）:**
```json
{
  "patterns": ["小敏", "肖明", "小名", "晓明"],
  "description": "团队技术负责人，主要讨论编程相关话题"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| patterns | string[] | ASR 可能误识别的同音/近音名字形式（不区分大小写）|
| description | string | 用户描述，帮助 LLM 判断对话意图 |

**响应:**
```json
{
  "user_id": "xiaoming",
  "updated": ["patterns", "description"],
  "config": {
    "user_id": "xiaoming",
    "name": "小明",
    "patterns": ["小敏", "肖明", "小名", "晓明"],
    "description": "团队技术负责人，主要讨论编程相关话题"
  }
}
```

**错误:** `404` - 用户不存在

---

## AI 助手说话注入（接口可用于开发者和AI自动化测试！）

### POST /api/v1/ai-speak

AI 助手将回复文本注入系统。注入后会写入数据库、更新状态机、通过 WebSocket 广播。

**请求体:**
```json
{
  "ai_id": "ai_001",
  "text": "这段代码的问题是缺少错误处理",
  "group_id": "grp_abc123",
  "target_users": ["张浩然"]
}
```

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| ai_id | string | 是 | - | AI 助手 ID（需在 ai_assistants.yaml 中配置） |
| text | string | 是 | - | 回复文本 |
| group_id | string | 否 | null | 对话组ID |
| target_users | string[] | 否 | [] | 目标用户列表（被设为 listening 状态） |

**响应:**
```json
{
  "segment_id": "seg_5e6f7g8h",
  "ai_id": "ai_001",
  "group_id": "grp_abc123",
  "status": "injected"
}
```

**错误:**
- `404` - AI 助手不存在
- `400` - text 为空

---

## 用户文字输入（接口可用于开发者和AI自动化测试！）

### POST /api/v1/user-speak

用户绕过语音转文字，直接输入文本。会走完整管线：去重 → 意图识别 → 状态机 → AI 行为推荐。

**请求体:**
```json
{
  "speaker_id": "张浩然",
  "text": "笨笨虾，帮我看看这段代码",
  "group_id": null
}
```

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| speaker_id | string | 是 | - | 用户ID（需是注册用户） |
| text | string | 是 | - | 文本内容 |
| group_id | string | 否 | null | 加入指定对话组（状态机也可能自动分配） |

**响应:**
```json
{
  "segment_id": "seg_9a0b1c2d",
  "speaker_id": "张浩然",
  "group_id": "grp_abc123",
  "intent": {
    "intent_type": "question",
    "target_users": ["ai_001"],
    "ai_call": ["ai_001"],
    "ai_call_confidence": "explicit",
    "summary": "用户请求AI查看代码"
  },
  "ai_actions": [
    {
      "ai_id": "ai_001",
      "action": "respond",
      "target_users": ["张浩然"],
      "confidence": 0.95,
      "reason": "用户 张浩然 明确召唤 + question"
    }
  ],
  "status": "processed"
}
```

**错误:**
- `404` - 用户不存在
- `400` - text 为空

**状态值:**
- `processed` - 完整管线处理完成
- `duplicate` - 被去重过滤

---

## Webhook

### POST /api/v1/webhook/test

Webhook 测试端点，用于接收和记录 AI 回调。

**请求体:** 任意 JSON（通常来自 AI 行为推荐模块的回调）。

**Webhook 回调 Payload 格式:**

当系统判定 AI 需要响应时，会 POST 到 AI 助手配置的 `callback_url`：

```json
{
  "ai_id": "ai_001",
  "group_id": "grp_abc123",
  "trigger_segment": {
    "segment_id": "seg_1a2b3c4d",
    "transcript": "笨笨虾，帮我看看这段代码",
    "speaker_id": "张浩然",
    "start_time": "2025-03-08T10:35:00"
  },
  "target_users": ["张浩然"],
  "dialogue_context": [
    {
      "speaker_id": "张浩然",
      "transcript": "这段代码写得对吗",
      "start_time": "2025-03-08T10:34:50"
    }
  ],
  "context_api_url": "http://localhost:8000/api/v1/dialogues/grp_abc123/context",
  "recommended_response": null,
  "timestamp": "2025-03-08T10:35:01"
}
```

AI 助手收到回调后，可通过 `context_api_url` 获取更多上下文，然后通过 `POST /api/v1/ai-speak` 注入回复。

**响应:**
```json
{
  "status": "received",
  "ai_id": "ai_001"
}
```

---

## WebSocket 实时推送

### WS /api/v1/ws/state

WebSocket 端点，实时推送系统状态变化。

**连接:** `ws://localhost:8000/api/v1/ws/state`

**心跳:** 客户端定期发送 `ping`，服务端回复 `pong`。

**推送事件类型:**

#### 1. new_segment - 新语音片段

```json
{
  "type": "new_segment",
  "data": {
    "segment_id": "seg_1a2b3c4d",
    "speaker_id": "张浩然",
    "transcript": "你好，今天天气怎么样",
    "start_time": "2025-03-08T10:30:00",
    "is_ai_speak": false,
    "is_user_speak": false
  }
}
```

#### 2. state_change - 状态变化

```json
{
  "type": "state_change",
  "data": {
    "group_id": "grp_abc123",
    "speaker_id": "张浩然",
    "speaker_state": "speaking",
    "user_states": {
      "张浩然": {
        "state": "speaking",
        "dialogue_groups": ["grp_abc123"],
        "last_spoke_at": "2025-03-08T10:30:00"
      }
    }
  }
}
```

#### 3. ai_action - AI 行为推荐

```json
{
  "type": "ai_action",
  "data": {
    "actions": [
      {
        "ai_id": "ai_001",
        "action": "respond",
        "target_users": ["张浩然"],
        "reason": "用户 张浩然 明确召唤 + question",
        "confidence": 0.95
      }
    ],
    "trigger_transcript": "笨笨虾，帮我看看代码"
  }
}
```

#### 4. intent_debug - 意图调试信息

```json
{
  "type": "intent_debug",
  "data": {
    "segment_id": "seg_1a2b3c4d",
    "speaker_id": "张浩然",
    "transcript": "笨笨虾，帮我看看代码",
    "messages": [
      {"role": "system", "content": "..."},
      {"role": "user", "content": "..."}
    ],
    "response": "LLM 原始回复...",
    "model_key": "qwen2.5-qwq-turbo-openrouter",
    "parsed": {
      "intent_type": "question",
      "target_users": ["ai_001"],
      "ai_call": ["ai_001"]
    },
    "timestamp": "2025-03-08T10:30:01"
  }
}
```

---

## Dashboard

### GET / 或 GET /dashboard

访问 Web 管理仪表盘，实时显示系统运行状态。

**功能:**
- 实时语音片段流
- 活跃对话组列表
- 用户状态监控
- AI 行为推荐展示
- LLM 意图分析调试面板
- 用户文字输入面板（选择说话人 + 输入文字）
- 暂停/恢复显示
- 清空显示

**地址:** `http://localhost:8000/dashboard`

---

## 状态枚举值

### 用户状态 (UserState)
| 值 | 说明 |
|---|------|
| speaking | 正在说话 |
| listening | 正在听 |
| silent | 沉默 |
| inactive | 不活跃 |

### 对话组状态 (DialogueStatus)
| 值 | 说明 |
|---|------|
| active | 活跃 |
| paused | 暂停 |
| ended | 已结束 |

### AI 行为 (AIActionType)
| 值 | 说明 |
|---|------|
| respond | 需要回复 |
| keep_listening | 继续监听 |
| ignore | 忽略 |

### 意图类型 (IntentType)
| 值 | 说明 |
|---|------|
| question | 疑问 |
| statement | 陈述 |
| greeting | 问候 |
| command | 指令 |
| ambient | 环境/闲聊 |

### AI 召唤置信度 (ai_call_confidence)
| 值 | 说明 |
|---|------|
| explicit | 明确召唤（直呼名字） |
| contextual | 上下文暗示 |
| none | 未召唤 |

---

## 错误响应格式

所有错误统一返回:

```json
{
  "detail": "错误描述信息"
}
```

常见 HTTP 状态码:
- `200` - 成功
- `400` - 请求参数错误
- `404` - 资源不存在
- `422` - 请求体格式错误 (Pydantic 验证失败)
- `500` - 服务器内部错误
