# AlwaysListening 下一阶段规划

## Plan: 修复注册用户 + 对话上下文API + AI说话注入

修复意图识别中"暂无注册用户"bug，添加供外部AI助手查询对话上下文的API接口，以及AI助手将回复内容注入系统的机制。

---

## 项目完成度总结

### 已完成 (Phase 0-7 + 优化)
- Phase 0 基础架构 ✅ (config, logger, database, llm_client, models)
- Phase 1 音频采集 ✅ (audio_capture.py + VAD)
- Phase 2 ASR转写 ✅ (asr_worker.py + SenseVoice)
- Phase 3 声纹识别 ✅ (speaker_id.py + WeSpeaker)
- Phase 4 去重+意图 ✅ (dedup_clean.py + intent_engine.py)
- Phase 5 状态机+AI行为 ✅ (state_machine.py + ai_action.py)
- Phase 6 API接口 ✅ (server, dialogues, segments, state, users, ws, webhooks)
- Phase 7 主控集成 ✅ (main.py 编排器)
- 优化: torchaudio兼容 ✅, dedup修复 ✅, OpenRouter ✅, Dashboard ✅, 意图prompt升级 ✅, intent_debug广播 ✅

### 待完成 (本次规划)
1. ~~Bug修复: 注册用户始终为空 + target_users约束~~ ✅ 已完成
2. ~~新功能: 对话上下文查询API~~ ✅ 已完成
3. ~~新功能: AI助手说话注入机制~~ ✅ 已完成

---

## 步骤

### Phase A: 修复注册用户Bug

**问题根因**: `SpeakerIdentifier` 在独立进程中从 `speaker_files/speaker_raw_files/` 文件夹注册声纹，但这些说话人名从未写入 `registered_users` DB表。`IntentEngine._build_registered_users_text()` 查DB得到空结果，导致LLM始终看到"暂无注册用户"。

**步骤:**

A1. **main.py `init()` 中自动同步声纹目录到DB** (*核心修复*)
   - 在 `SystemOrchestrator.init()` 中，数据库初始化之后，扫描 `speaker_files/speaker_raw_files/` 下所有子文件夹
   - 每个子文件夹名 = speaker_name，检查 `registered_users` 表是否已存在同名用户
   - 不存在则调用 `db.insert_user(user_id=speaker_name, name=speaker_name, user_type="human")`
   - 若子文件夹中有 wav 文件，同时标记 `voiceprint_enrolled=1`
   - 相关文件: `main.py` → `init()` 方法

A2. **约束 target_users 的可选范围**
   - 修改 `IntentEngine.USER_PROMPT_TEMPLATE`，在 target_users 注释中明确列出"只能从注册用户中选择，或为空数组"
   - `_build_registered_users_text()` 输出需包含"target_users 只能填以下名字之一或为空"的提示
   - 相关文件: `core/intent_engine.py` → `USER_PROMPT_TEMPLATE` 和 `_build_registered_users_text()`

### Phase B: 对话上下文查询API

**目标**: 供外部AI助手获取触发它的那个对话组的完整对话内容，用于生成上下文感知的回复。

**步骤:**

B1. **audio_segments 表添加 group_id 列** (*依赖: 无*)
   - `database.py` 的 `init_db()` 中，`audio_segments` 表新增 `group_id TEXT` 列
   - 兼容已有数据: 用 `ALTER TABLE ... ADD COLUMN` 或在 `init_db` 中使用 `IF NOT EXISTS`
   - 新增DB方法: `get_segments_by_group(group_id, limit=50) -> List[dict]`
   - 相关文件: `storage/database.py`

B2. **状态机写入时同步标记 group_id** (*依赖: B1*)
   - `StateMachine.process()` 中，在确定 `group_id` 后，调用 `db.update_segment(segment_id, group_id=group_id)`
   - 相关文件: `core/state_machine.py` → `process()` 方法

B3. **新增 REST 端点: 对话组上下文查询** (*依赖: B1*)
   - `GET /api/v1/dialogues/{group_id}/context`
   - 返回该对话组的全部语音片段（按时间顺序），包含 speaker_id、transcript、start_time、is_duplicate
   - 支持 `limit` 参数（默认100）
   - 相关文件: `api/routes/dialogues.py`

B4. **改进 Webhook payload 中的 dialogue_context** (*依赖: B1, 并行于 B3*)
   - `ai_action.py` 的 `_trigger_webhook()` 中，改用 `db.get_segments_by_group(group_id)` 获取对话组完整上下文，替代当前的 `get_recent_segments(limit=5)`
   - Payload 中添加 `group_id` 字段，方便AI助手后续回调查询
   - 同时在 Payload 添加 `context_api_url` 字段，告知AI助手可通过什么URL查询更多上下文
   - 相关文件: `core/ai_action.py` → `_trigger_webhook()`

### Phase C: AI助手说话注入机制

**目标**: AI助手处理完请求后，可将回复文本注入系统，作为数据库中的一条segment存在，同时刷新状态机和WebSocket。

**步骤:**

C1. **新增 REST 端点: AI说话注入** (*并行于 B*)
   - `POST /api/v1/ai-speak`
   - 请求体: `{"ai_id": "ai_001", "text": "回复内容", "group_id": "grp_xxx", "target_users": ["user1"]}`
   - 鉴权: 验证 ai_id 存在于 ai_assistants 配置中
   - 处理逻辑:
     1. 创建 segment: `segment_id=seg_{uuid}`, `speaker_id=ai_id`, `transcript=text`, `audio_path=""`, `group_id=group_id`
     2. 插入 `audio_segments` 表
     3. 更新对话组 `last_active_at`
     4. 通过状态机更新用户状态: AI → speaking, target_users → listening
     5. WebSocket 广播 `new_segment` 和 `state_change` 事件
   - 返回: `{"segment_id": "...", "status": "injected"}`
   - 相关文件: 新建 `api/routes/ai_speak.py`, 修改 `api/server.py` 挂载路由

C2. **状态机支持AI说话人** (*依赖: C1*)
   - `state_machine.py` 中的 `_set_user_state()` 需要能处理 AI 用户 (ai_id 格式)
   - 验证当前逻辑是否兼容（AI加入对话组、AI的状态转移）
   - 如果不兼容需要适配
   - 相关文件: `core/state_machine.py`

C3. **在 server.py 中挂载新路由并注入上下文** (*依赖: C1*)
   - `api/server.py` 中 import 并 include ai_speak_router
   - 确保 ai_speak 端点能访问 db, state_machine, ws_manager, config
   - 相关文件: `api/server.py`

---

## 相关文件

- `main.py` — A1: init()中添加声纹用户同步逻辑
- `core/intent_engine.py` — A2: USER_PROMPT_TEMPLATE 和 _build_registered_users_text() 修改
- `storage/database.py` — B1: audio_segments加group_id列, 新增get_segments_by_group()
- `core/state_machine.py` — B2: process()中写入group_id到segment; C2: 验证AI用户兼容性
- `api/routes/dialogues.py` — B3: 新增 GET /dialogues/{group_id}/context
- `core/ai_action.py` — B4: _trigger_webhook()改用对话组上下文
- `api/routes/ai_speak.py` — C1: 新建AI说话注入端点 (NEW FILE)
- `api/server.py` — C3: 挂载ai_speak路由

---

## 验证

1. **A1验证**: 启动系统后，调用 `GET /api/v1/users`，确认 speaker_files 中的说话人已自动出现在注册用户列表
2. **A2验证**: 查看 Dashboard 的 LLM 调试面板，确认 user prompt 中"注册用户"不再显示"暂无"，且包含正确的用户名列表
3. **B1+B2验证**: 对话进行后，查询 `audio_segments` 表，确认 `group_id` 字段被正确填充
4. **B3验证**: 调用 `GET /api/v1/dialogues/{group_id}/context`，返回正确的对话组内所有片段
5. **B4验证**: 检查 Webhook payload，确认 `dialogue_context` 包含对话组内完整上下文而非全局最近5条
6. **C1验证**: 调用 `POST /api/v1/ai-speak`，检查DB中出现AI说话记录，WebSocket收到广播
7. **C2验证**: AI说话注入后，Dashboard显示AI用户状态变为speaking，对话组正确更新
8. **端到端**: AI被触发 → Webhook回调 → 外部AI查询上下文 → AI生成回复 → POST /ai-speak注入 → Dashboard实时显示

---

## 决策
- segment-to-group关联: 在audio_segments表加group_id列（直接外键，而非时间+参与者推算）
- AI说话注入speaker_id: 用ai_id（如ai_001），显示时可映射为name
- 声纹用户同步: 启动时自动从speaker_files目录同步到registered_users表
- 不在本次范围: 多麦克风、流式ASR、情感分析、分布式

## 执行顺序
A1 → A2 → B1 → B2 (+ B3 并行 B4) → C1 → C2 → C3
- A1、A2 互相独立，可并行
- B1 是 B2/B3/B4 的前置
- B3 和 B4 可并行
- C1 和 B 系列可并行
- C2 依赖 C1
- C3 依赖 C1

---

## Phase D: 用户文字输入接口 + Dashboard 输入面板

**目标**: 允许用户像 AI 助手那样，通过接口直接绕过语音转文字，输入文本内容。Dashboard 增加输入 UI，可选择说话人并提交文字。

**步骤:**

D1. **新增 REST 端点: 用户文字注入** ✅
   - `POST /api/v1/user-speak`
   - 请求体: `{"speaker_id": "张浩然", "text": "测试内容", "group_id": "grp_xxx"(可选)}`
   - 验证 speaker_id 存在于注册用户表中
   - 写入 audio_segments 表，通过完整管线（去重→意图→状态机→AI行为）
   - WebSocket 广播新片段
   - 相关文件: 新建 `api/routes/user_speak.py`, 修改 `api/server.py`

D2. **Dashboard 增加用户输入面板** ✅
   - 添加用户选择下拉框（从 /api/v1/users 获取注册用户列表）
   - 添加文本输入框和发送按钮
   - 调用 POST /api/v1/user-speak 提交
   - 相关文件: `api/dashboard.html`

---

## Phase E: AI 助手测试程序

**目标**: 编写独立的 AI 助手模拟器，完全模拟外部 AI，通过对外接口接入并交互。

**步骤:**

E1. **创建 AI 测试 Bot** ✅
   - 新建 `tools/ai_test_bot.py`
   - 启动 HTTP 服务器接收 Webhook 回调
   - 收到触发后，调用 `GET /api/v1/dialogues/{group_id}/context` 获取对话上下文
   - 调用 LLM 生成回复
   - 通过 `POST /api/v1/ai-speak` 注入回复
   - 支持命令行配置: API 地址、监听端口、AI ID、模型选择
   - 相关文件: 新建 `tools/ai_test_bot.py`

---

## Phase F: VAD 参数自动调优

**目标**: 将 VAD 参数独立化管理，并提供自动调参脚本帮助用户在不同环境下找到最佳 VAD 参数。

**步骤:**

F1. **创建 VAD 自动调参脚本** ✅
   - 新建 `tools/vad_tuner.py`
   - 交互式流程:
     1. 录制环境背景噪声（5秒），计算基准能量
     2. 提示用户说话，录制语音样本
     3. 分析语音/静音能量分布，计算最佳阈值
     4. 显示推荐参数对比当前参数
     5. 可选自动写入 settings.yaml
   - 相关文件: 新建 `tools/vad_tuner.py`

---

## Phase G: API 接口文档

**目标**: 根据 api/ 下的所有路由，撰写完整的 API 和接口文档。

**步骤:**

G1. **撰写 API 文档** ✅
   - 新建 `docs/API.md`
   - 覆盖所有 REST 端点和 WebSocket 端点
   - 每个端点包含: URL、方法、参数、请求体、响应示例、错误码
   - 相关文件: 新建 `docs/API.md`

---

## Phase H: 项目 README

**目标**: 根据整个项目内容，撰写完整的 README 文档。

**步骤:**

H1. **撰写 README** ✅
   - 新建 `README.md`
   - 包含: 项目简介、架构图、技术栈、安装部署、配置说明、使用方法、API 概览、目录结构
   - 相关文件: 新建 `README.md`
