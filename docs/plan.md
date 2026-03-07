# AlwaysListening - VoiceIntentSystem 开发规划

## Plan: 语音意图识别系统 MVP 开发

基于 VoiceIntentSystem-SPEC.md 规格文档，在 AlwaysListening 目录下从零搭建一套 24 小时运行的语音监听与意图识别系统。MVP 目标：1 个麦克风、2 个注册用户、1 个 AI 助手、本地推理。复用 SenseVoice-main 的音频采集/ASR 模式和 MOMOJEE 的 Listener/SpeakerDetector/状态机/LLM 集成模式作为参考模板。

---

## Phase 0: 项目基础架构搭建

**目标**：建立项目骨架、配置体系、日志、数据库

### 步骤

1. **创建项目目录结构**
   ```
   AlwaysListening/
   ├── config/
   │   ├── settings.yaml          # 主配置文件（ASR/声纹/LLM/VAD/状态机参数）
   │   ├── models.yaml            # LLM 模型配置（本地 Ollama + 云端硅基流动）
   │   └── ai_assistants.yaml     # AI助手配置（唤醒词/回调URL/规则）
   ├── core/
   │   ├── __init__.py
   │   ├── audio_capture.py       # 音频采集 + VAD
   │   ├── asr_worker.py          # 语音转文字
   │   ├── speaker_id.py          # 声纹识别
   │   ├── dedup_clean.py         # 去重与清洗
   │   ├── intent_engine.py       # 意图识别引擎
   │   ├── state_machine.py       # 状态机引擎
   │   └── ai_action.py           # AI行为推荐
   ├── storage/
   │   ├── __init__.py
   │   ├── database.py            # 数据库模型 + 操作（SQLite MVP）
   │   └── models.py              # 数据模型定义（Pydantic）
   ├── api/
   │   ├── __init__.py
   │   ├── server.py              # FastAPI 主服务
   │   ├── routes/
   │   │   ├── dialogues.py       # 对话查询接口
   │   │   ├── segments.py        # 语音片段接口
   │   │   ├── state.py           # 状态查询接口
   │   │   ├── users.py           # 用户注册接口
   │   │   └── ws.py              # WebSocket 推送
   │   └── webhooks.py            # AI回调 Webhook
   ├── utils/
   │   ├── __init__.py
   │   ├── logger.py              # 日志系统
   │   ├── config_loader.py       # 配置加载（支持热加载）
   │   └── llm_client.py          # LLM调用封装（Ollama/OpenAI）
   ├── main.py                    # 主入口
   ├── requirements.txt
   └── README.md
   ```

2. **配置体系** (`config/settings.yaml`)
   - 参考 SPEC 文档 Section 4 所有可配参数
   - 支持热加载（watchdog 或定时重读）
   - 包含：VAD 参数、ASR provider 选择、声纹阈值、LLM 配置、状态机超时、队列大小等

3. **日志系统** (`utils/logger.py`)
   - 参考 MOMOJEE 的 `logger.py`（ProjectLogger 单例，RotatingFileHandler，线程安全）
   - 保持同样格式：`timestamp | LEVEL | source | funcName:line | message`

4. **数据库** (`storage/database.py`)
   - MVP 使用 SQLite（参考 SenseVoice-main 和 MOMOJEE 的 `asr_results_db.py`）
   - 实现 SPEC Section 3 的所有数据模型表：
     - `registered_users` (user_id, name, type, voiceprint_enrolled, voiceprint_features, ai_config, created_at)
     - `audio_segments` (segment_id, source_mic, start_time, end_time, duration_sec, audio_path, transcript, speaker_id, confidence, is_duplicate, created_at)
     - `dialogue_groups` (group_id, participants JSON, status, created_at, last_active_at, ended_at)
     - `user_states` (user_id, state, dialogue_groups JSON, last_spoke_at, updated_at)
     - `ai_actions` (ai_id, action, target_users JSON, reason, suggested_response, confidence, trigger_segment_id, created_at)

5. **数据模型** (`storage/models.py`)
   - 使用 Pydantic 定义 SPEC Section 3 的所有结构：RegisteredUser, AudioSegment, DialogueGroup, UserState, AIAction
   - 用于 API 输入/输出序列化 + 内部类型安全

6. **LLM 客户端** (`utils/llm_client.py`)
   - 参考 MOMOJEE 的 `utils.py` 中 `Responsor` 类的设计模式
   - **双轨支持**：Ollama（本地）+ OpenAI 兼容 API（云端）
   - **模型配置** (`config/models.yaml`)：
     ```yaml
     models:
       # 本地 Ollama 模型
       qwen2.5-0.5b-local:
         provider: ollama
         base_url: "http://localhost:11434"
         model: "qwen2.5:0.5b-instruct-fp16"
       qwen3-1.7b-local:
         provider: ollama
         base_url: "http://localhost:11434"
         model: "qwen3:1.7b"
       qwen3.5-4b-local:
         provider: ollama
         base_url: "http://localhost:11434"
         model: "Qwen3.5:4B"
       # 云端模型（硅基流动，OpenAI 兼容接口）
       qwen2.5-0.5b-cloud:
         provider: openai_compatible
         base_url: "https://api.siliconflow.cn/v1"
         api_key: "${SILICONFLOW_API_KEY}"  # 从环境变量读取
         model: "Qwen/Qwen2.5-0.5B-Instruct"
       qwen3-1.7b-cloud:
         provider: openai_compatible
         base_url: "https://api.siliconflow.cn/v1"
         api_key: "${SILICONFLOW_API_KEY}"
         model: "Qwen/Qwen3-1.7B"
       qwen3.5-4b-cloud:
         provider: openai_compatible
         base_url: "https://api.siliconflow.cn/v1"
         api_key: "${SILICONFLOW_API_KEY}"
         model: "Qwen/Qwen3.5-4B"
     
     # 各场景默认模型（支持运行时切换）
     defaults:
       intent_recognition: qwen3-1.7b-local    # 意图识别
       text_optimization: qwen2.5-0.5b-local   # 文本优化
       group_naming: qwen2.5-0.5b-local        # 分组命名
       fallback: qwen2.5-0.5b-cloud            # 本地不可用时降级到云端
     ```
   - **实现方式**：统一使用 `openai` Python 库
     - Ollama：`OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")`
     - 云端：`OpenAI(base_url="https://api.siliconflow.cn/v1", api_key=key)`
   - 统一接口 `async def call_llm(messages, model_key, tools=None) -> dict`
   - 支持运行时模型切换（通过 model_key 选择不同配置）
   - 自动 fallback：本地模型超时/失败时切换到云端
   - 使用 asyncio 原生异步

### 相关参考文件
- `MOMOJEE/logger.py` — 日志模式：单例、旋转文件、线程安全
- `MOMOJEE/asr_results_db.py` — 数据库操作模式：init_db(), insert/update/query
- `MOMOJEE/utils.py` — Responsor LLM 调用封装：模型配置 JSON、OpenAI/Ollama 双轨
- `SenseVoice-main/asr_results_db.py` — 更简洁的 SQLite 操作参考

### 验证
- [ ] `python main.py` 能启动且日志正常输出
- [ ] 数据库表全部正确创建
- [ ] 配置文件加载正常（settings.yaml + models.yaml + ai_assistants.yaml）
- [ ] LLM 客户端能成功调用本地 Ollama（qwen2.5:0.5b-instruct-fp16）
- [ ] LLM 客户端能成功调用云端硅基流动
- [ ] model_key 切换正确生效

---

## Phase 1: 音频采集层

**目标**：实现麦克风监听 + VAD 检测 + 录音片段管理

### 步骤

7. **音频采集模块** (`core/audio_capture.py`)
   - **直接参考** `SenseVoice-main/listenerProMax.py` 的 `AudioRecorder` 类设计
   - 关键复用：
     - `detect_silence()` 静态方法（滑动窗口能量判断）
     - `is_effective_audio()` 带通滤波（250-3400Hz 巴特沃斯）+ 能量阈值
     - `save_wav()` 保存逻辑
   - **改造为 async**：使用 `asyncio.Queue` 替代 `multiprocessing.Queue`
   - 使用 `sounddevice.InputStream` + callback 模式
   - VAD 参数从 `config/settings.yaml` 读取（不硬编码）
   - 输出：音频片段路径 → `audio_segment_queue`

8. **录音片段管理**
   - 自动创建带时间戳的录音目录
   - 片段元数据（开始/结束时间、时长、麦克风 ID）随路径一起入队
   - 实现最大录音时长截断（SPEC: 依据 ASR 处理能力调整）

### 相关参考文件
- `SenseVoice-main/listenerProMax.py` — AudioRecorder 类：完整的采集+VAD+保存实现
- `SenseVoice-main/listenerPro.py` — 多进程模式参考
- SPEC Section 4.1 — VAD 参数定义

### 验证
- [ ] 启动后正确监听麦克风
- [ ] 说话时触发录音，静音时正确截断保存
- [ ] 纯静音/背景噪音不产生录音文件
- [ ] `audio_segment_queue` 正确接收文件路径 + 元数据

---

## Phase 2: 语音转文字 (ASR Worker)

**目标**：实现音频到文本的转写

### 步骤

9. **ASR Worker** (`core/asr_worker.py`)
   - **参考** `SenseVoice-main/listenerProMax.py` 的 `ASRRecognizer` 类
   - 消费 `audio_segment_queue`，产出到 `transcript_queue`
   - **双 Provider 支持**（在 `config/settings.yaml` 中配置）：
     - **本地 SenseVoice**（MVP 默认）：`iic/SenseVoiceSmall` + `fsmn-vad`，独立进程（CUDA 隔离）
     - **云端自建 API**：POST `http://unischedulersuper.online/api/agent/speech-to-text/`
       ```python
       # 调用方式
       with open(wav_path, "rb") as f:
           resp = requests.post(
               f"{base_url}/api/agent/speech-to-text/",
               files={"audio": (filename, f, "audio/wav")}
           )
       text = resp.json()  # 按实际返回格式解析
       ```
   - **ASR 配置** (`config/settings.yaml`):
     ```yaml
     asr:
       provider: sensevoice  # sensevoice | cloud_api
       sensevoice:
         model: "iic/SenseVoiceSmall"
         vad_model: "fsmn-vad"
         device: "cuda:0"
         vad_max_single_segment_time: 30000
         batch_size_s: 60
         merge_length_s: 15
       cloud_api:
         base_url: "http://unischedulersuper.online"
         endpoint: "/api/agent/speech-to-text/"
         timeout: 30
     ```
   - 支持运行时通过配置切换 provider
   - **独立进程运行**（与 listenerProMax.py 方案一致），通过 `multiprocessing.Queue` 与主 asyncio 桥接

10. **ASR 结果入库**
    - 转写完成后将 AudioSegment 写入数据库
    - 记录 wav_path, transcript, start_time, end_time, duration_sec
    - speaker_id 此时先留空，由后续 Speaker ID 填充

### 相关参考文件
- `SenseVoice-main/listenerProMax.py` — ASRRecognizer：模型加载、recognize()、recognizer_worker()
- `SenseVoice-main/api.py` — FastAPI ASR 服务模式（如需远程 ASR 可参考）
- SPEC Section 4.2 — ASR 配置

### 验证
- [ ] 本地 SenseVoice：录音文件被正确消费并转写
- [ ] 云端 API：录音文件通过 HTTP 上传正确转写
- [ ] 中文/英文混合语音转写质量可接受
- [ ] 30 秒片段转写时间 ≤1 秒（本地 SPEC 要求）
- [ ] Provider 切换配置生效
- [ ] 转写结果正确写入数据库

---

## Phase 3: 声纹识别 (Speaker ID)

**目标**：实现说话人识别与注册

### 步骤

11. **声纹识别模块** (`core/speaker_id.py`)
    - **参考** MOMOJEE 的 `SpeakerDetector.py`：
      - WeSpeaker 模型加载
      - `detect_speaker(wav_path)` → speaker_name + confidence
      - 声纹注册：从 `speaker_files/` 目录自动加载
    - **改造**：
      - 添加用户注册 API 支持（POST /api/v1/users/{user_id}/voiceprint）
      - 声纹特征存入数据库 `registered_users` 表
      - 支持 unknown_speaker 标记（SPEC 4.3）
      - 配置化 similarity_threshold

12. **并行处理集成**
    - Speaker ID 与 ASR 可以并行处理同一音频片段
    - 两者结果合并后进入 `transcript_queue`

### 相关参考文件
- `MOMOJEE/SpeakerDetector.py` — WeSpeaker 声纹：detect_speaker(), 自动注册, 置信度校验
- `MOMOJEE/listener.py` — detect_and_mark_speaker() 的集成模式
- SPEC Section 4.3 — 声纹识别参数

### 验证
- [ ] 注册 2 个用户声纹
- [ ] 实时录音中正确识别已注册用户
- [ ] 未注册用户标记为 unknown_speaker
- [ ] 识别准确率 ≥90%（SPEC 要求）

---

## Phase 4: 去重与清洗 + 意图识别引擎

**目标**：过滤重复/无效语音，实现 LLM 意图分析

### 步骤

13. **去重与清洗** (`core/dedup_clean.py`)
    - **去重**（SPEC 4.4）：
      - 5 秒时间窗口 + 同一说话人 + 文本相似度 >80%（Levenshtein）
      - 标记 `is_duplicate = true`
    - **清洗**：
      - 参考 MOMOJEE `listener.py` 的 `_fallback_validity_check()` 逻辑
      - 去除纯语气词（嗯啊那个）、太短（<2 字）、纯数字/符号
    - 清洗后有效片段继续进入意图分析

14. **上下文管理器** (`core/intent_engine.py` 内部)
    - 维护每个对话组的最近 N 条历史
    - 对话组内：最近 5 条
    - 对话组外：最近 1 条（跨组上下文）
    - 从数据库实时查询

15. **意图识别引擎** (`core/intent_engine.py`)
    - 消费 `transcript_queue`（经过去重清洗后的）
    - **LLM Prompt**：严格按照 SPEC Section 4.5 的结构
    - 输入：当前文本 + 说话人 + 对话组历史 + 注册用户列表
    - 输出 JSON：target_users, intent_type, dialogue_effect, ai_call, reasoning
    - 使用 `utils/llm_client.py` 调用 Ollama
    - 结果进入 `intent_queue`
    - **降级逻辑**（参考 MOMOJEE listener 的状态降级模式）：
      - LLM 不可用时使用规则引擎兜底
      - 规则：唤醒词匹配（参考 MOMOJEE listener 的 `agent_name_list` + `awaking_words_prefix_list`）

### 相关参考文件
- `MOMOJEE/listener.py` — `_fallback_validity_check()` 清洗逻辑、`detect_is_calling()` 唤醒词匹配
- `MOMOJEE/listener.py` — `detect_and_mark_group()` 分组上下文管理模式
- `MOMOJEE/fallback_group_matching_check.py` — 文本相似度匹配
- SPEC Section 4.4, 4.5 — 去重规则 + LLM Prompt 结构

### 验证
- [ ] 重复语音被正确去重
- [ ] 无效语音（纯语气词、太短）被过滤
- [ ] LLM 正确返回意图分析 JSON
- [ ] 明确 @AI 的话被识别为 `ai_call`
- [ ] LLM 降级时规则引擎仍可工作

---

## Phase 5: 状态机引擎

**目标**：实现对话状态跟踪与用户状态管理

### 步骤

16. **状态机引擎** (`core/state_machine.py`)
    - 消费 `intent_queue`
    - 实现 SPEC Section 4.6 的四种用户状态：speaking / listening / silent / inactive
    - 实现对话组状态：active / paused / ended
    - **状态转移规则**（SPEC 4.6）：
      - 新对话 → 创建 DialogueGroup
      - 已有对话中说话 → speaker=speaking, 其余=listening
      - 静默超时 10s → silent
      - 全员沉默 120s → paused
      - 600s 无活动 → ended
    - **分组逻辑**参考 MOMOJEE `listener.py` 的 `detect_and_mark_group()` 设计思路
    - 参考 MOMOJEE `CallDetector.py` 的状态转移模式（WAITING_WAKEUP → IN_CONVERSATION → SUSPENDED）
    - 超时检测使用 asyncio 定时任务

17. **AI 行为推荐** (`core/ai_action.py`)
    - 消费状态机输出
    - 实现 SPEC Section 4.7 的决策矩阵
    - 输出 AIAction：respond / keep_listening / ignore
    - 触发 Webhook 回调（如配置了 callback_url）

### 相关参考文件
- `MOMOJEE/CallDetector.py` — 状态机模式：3 状态 + TransitionDetector + 学习系统
- `MOMOJEE/listener.py` — detect_and_mark_group() 分组检测链
- SPEC Section 4.6, 4.7 — 状态定义、转移规则、AI 决策矩阵

### 验证
- [ ] 两人对话正确创建/更新对话组
- [ ] 用户状态实时正确（speaking/listening/silent/inactive）
- [ ] 超时规则正确触发（10s/120s/600s）
- [ ] AI 被 @ 时推荐 respond
- [ ] 纯人际对话时推荐 ignore
- [ ] 状态机正确率 100%（SPEC 要求）

---

## Phase 6: API 接口层

**目标**：实现 REST API + WebSocket + Webhook

### 步骤

18. **FastAPI 主服务** (`api/server.py`)
    - 参考 `SenseVoice-main/api.py` 的 FastAPI 启动模式
    - 挂载所有路由
    - 启动时初始化各核心模块

19. **REST 路由**（`api/routes/` 下各文件）
    - 严格按照 SPEC Section 5.1 实现所有端点：
      - `GET /api/v1/dialogues` — 查询对话记录
      - `GET /api/v1/segments` — 查询语音片段
      - `GET /api/v1/state` — 获取当前状态
      - `POST /api/v1/users` — 注册新用户
      - `PUT /api/v1/users/{user_id}/voiceprint` — 上传声纹
      - `POST /api/v1/ai-assistants` — 注册 AI 助手

20. **WebSocket** (`api/routes/ws.py`)
    - `WS /api/v1/ws/state` — 推送新片段、状态变化、AI 行为推荐
    - 使用 FastAPI WebSocket + asyncio 事件广播

21. **Webhook** (`api/webhooks.py`)
    - AI 需要响应时 POST 到配置的 callback_url
    - 请求体严格按照 SPEC Section 5.3 格式

### 相关参考文件
- `SenseVoice-main/api.py` — FastAPI 服务模式：模型加载时机、端点设计
- SPEC Section 5 — 完整接口规范

### 验证
- [ ] 所有 REST 端点可用且返回格式符合 SPEC
- [ ] WebSocket 实时推送状态变化
- [ ] Webhook 在 AI 被召唤时正确触发
- [ ] API 响应 <200ms

---

## Phase 7: 主控与端到端集成

**目标**：将所有模块串联，实现完整数据流

### 步骤

22. **主控编排** (`main.py`)
    - 使用 asyncio 事件循环
    - 启动顺序：
      1. 加载配置
      2. 初始化数据库
      3. 加载模型（ASR + Speaker ID）— 独立进程
      4. 启动音频采集（协程）
      5. 启动 ASR Worker（进程 + asyncio 桥接）
      6. 启动 Speaker ID Worker（进程/协程均可）
      7. 启动去重清洗/意图识别/状态机（协程）
      8. 启动 FastAPI 服务器（uvicorn）
    - **进程/协程混合模型**：
      - 音频采集：主进程 asyncio 协程（sounddevice callback → asyncio.Queue）
      - ASR 推理：独立进程（CUDA）— 通过 multiprocessing.Queue 与 asyncio 桥接
      - Speaker ID：独立进程（CUDA）— 通过 multiprocessing.Queue 与 asyncio 桥接
      - 意图/状态机/API：asyncio 协程

23. **队列数据流**
    ```
    mic callback → audio_segment_queue → [ASR Worker (进程)] → transcript_queue
                                        → [Speaker ID (进程)]  ↗
    transcript_queue → [Dedup/Clean] → [Intent Engine] → intent_queue → [State Machine] → [AI Action → Webhook]
                                                                       → [WebSocket Push]
    ```

24. **Graceful Shutdown**
    - Ctrl+C / SIGTERM 信号处理
    - 有序停止各模块，确保当前片段处理完成
    - 队列排空

### 验证（端到端测试）
- [ ] TC001: 简单对话 — A 说"今天天气不错"，B 说"是啊去爬山吧"→ 正确创建对话组，AB 状态正确
- [ ] TC002: AI 被召唤 — A 说"小助手你觉得呢"→ 检测到 @ai_001，触发回调，推荐 respond
- [ ] TC003: 多人对话 — 三人顺序发言 → 自动加入同一对话组
- [ ] **端到端延迟 ≤5 秒**（SPEC 验收标准）
- [ ] 24 小时稳定运行测试

---

## 依赖关系与并行度

```
Phase 0 (基础) ──────────────────────────────────────→ 必须最先完成
    ↓
Phase 1 (采集) ───→ Phase 2 (ASR) ──→ Phase 4 (去重+意图) ──→ Phase 5 (状态机) ──→ Phase 7 (集成)
    ↓                                        ↑
Phase 3 (声纹) ──── *可与 Phase 2 并行* ─────┘
                                                                                        ↑
Phase 6 (API) ──── *可与 Phase 4/5 并行* ──────────────────────────────────────────────┘
```

- Phase 1+2+3 可大部分并行（采集→ASR 有依赖，但声纹独立）
- Phase 4 依赖 Phase 2+3 的输出
- Phase 5 依赖 Phase 4
- Phase 6 可与 Phase 4/5 并行开发
- Phase 7 需要所有 Phase 完成

---

## 关键技术决策

| 决策项 | MVP 选择 | 理由 |
|--------|----------|------|
| ASR 引擎 | SenseVoice 本地 + 云端自建 API 双 Provider | SenseVoice 已有完整实现(listenerProMax.py)；云端 API 作为无 GPU / 备选方案 |
| 声纹识别 | WeSpeaker | MOMOJEE 已验证可用 |
| LLM | Ollama 本地 + 硅基流动云端，统一 openai 库 | 本地：qwen2.5:0.5b/qwen3:1.7b/Qwen3.5:4B；云端同系列模型，model_key 切换，失败自动 fallback |
| LLM 库 | openai Python SDK | Ollama 和硅基流动都兼容 OpenAI 接口，一套代码双端通用 |
| 数据库 | SQLite | MVP 轻量，后续升 PostgreSQL |
| 消息队列 | asyncio.Queue + multiprocessing.Queue | MVP 轻量，CUDA 模型需跨进程独立运行 |
| API 框架 | FastAPI | SPEC 推荐，SenseVoice-main 已有参考 |
| 进程模型 | ASR 独立进程 + Speaker ID 独立进程 | 不共享显存，与 listenerProMax.py 方案一致 |

## 不在 MVP 范围内

- 多麦克风支持
- 分布式部署
- 声纹自适应学习
- 情感分析
- 连续转写（流式）
- PostgreSQL / Redis
- 统计报表 / 导出功能
