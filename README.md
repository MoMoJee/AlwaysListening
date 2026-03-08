# VoiceIntentSystem (AlwaysListening)

实时语音意图识别系统 —— 持续监听环境语音，自动识别说话人、分析对话意图、管理对话状态，并在需要时触发 AI 助手介入。

## 功能特性

- **实时语音采集**: 麦克风持续监听 + VAD 静音分割
- **ASR 语音转文字**: SenseVoice 小模型本地推理，支持中/英/日/韩/粤语
- **声纹识别**: WeSpeaker 中文声纹模型，自动识别已注册说话人
- **去重与清洗**: 时间窗口 + 文本相似度双重去重，过滤无效文本
- **意图识别**: LLM 分析对话意图、目标用户、AI 召唤意图（三级置信度）
- **对话状态机**: 自动创建/合并对话组，跟踪用户 speaking/listening/silent/inactive 状态
- **AI 行为推荐**: 根据意图和状态决定 AI 是否介入（respond/keep_listening/ignore）
- **Webhook 回调**: 触发时自动回调外部 AI 助手，携带对话上下文
- **REST API + WebSocket**: 完整的查询接口 + 实时状态推送
- **Web Dashboard**: 实时监控面板，可直接输入文字测试
- **用户文字输入**: 绕过语音，通过 API 直接输入文本走完整管线

## 系统架构

```
┌──────────┐    ┌──────────┐    ┌────────────┐
│  麦克风   │───→│ ASR 转写  │───→│  声纹识别   │
│ (进程1)  │    │ (进程2)   │    │  (进程3)    │
└──────────┘    └──────────┘    └──────┬─────┘
                                       │
                              ┌────────▼────────┐
                              │  去重 + 清洗     │
                              └────────┬────────┘
                                       │
                              ┌────────▼────────┐
                              │  意图识别 (LLM)  │
                              └────────┬────────┘
                                       │
                              ┌────────▼────────┐
                              │    状态机        │
                              │  (对话组管理)    │
                              └────────┬────────┘
                                       │
                   ┌───────────────────┼───────────────────┐
                   │                   │                   │
          ┌────────▼───────┐  ┌───────▼────────┐  ┌──────▼──────┐
          │  AI 行为推荐   │  │ WebSocket 推送  │  │  REST API   │
          │  + Webhook     │  │ (实时状态)      │  │  (查询)     │
          └────────────────┘  └────────────────┘  └─────────────┘
```

**进程模型:**
- 音频采集、ASR、声纹识别各运行在独立进程中（CUDA 隔离）
- 意图引擎、状态机、AI 行为推荐、API 服务运行在主进程的 asyncio 事件循环中
- 通过 `multiprocessing.Queue` 连接各进程

## 技术栈

| 组件 | 技术 |
|------|------|
| 语言 | Python 3.12 |
| ASR | FunASR (SenseVoice iic/SenseVoiceSmall) |
| 声纹 | WeSpeaker (中文声纹验证) |
| LLM | OpenAI SDK (Ollama 本地 / OpenRouter / SiliconFlow 云端) |
| API | FastAPI + Uvicorn + WebSocket |
| 数据库 | SQLite |
| 音频 | sounddevice + scipy (带通滤波) |
| GPU | CUDA 12.6 + PyTorch 2.x |

## 快速开始

### 环境要求

- Python 3.10+
- CUDA 12.x (GPU 推理)
- Windows / Linux
- 麦克风设备

### 安装

```bash
# 克隆项目
git clone <repo_url>
cd AlwaysListening

# 创建虚拟环境
python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux
source .venv/bin/activate

# 安装依赖
pip install -r requirements.txt
```

### 配置

1. **模型配置** - 编辑 `config/models.yaml`，配置 LLM 模型:
   - 本地 Ollama: 确保 Ollama 服务运行中 (`ollama serve`)
   - OpenRouter: 设置环境变量 `OPENROUTER_API_KEY`
   - SiliconFlow: 设置环境变量 `SILICONFLOW_API_KEY`

2. **AI 助手配置** - 编辑 `config/ai_assistants.yaml`:
   ```yaml
   ai_assistants:
     - ai_id: "ai_001"
       name: "笨笨虾"
       callback_url: "http://localhost:8080/webhook/ai_001"
       wake_rules:
         - type: explicit
           patterns: ["小助手", "笨笨虾"]
         - type: contextual
           topics: ["技术", "编程"]
   ```

3. **声纹注册** - 将说话人的 WAV 音频文件放入:
   ```
   speaker_files/speaker_raw_files/<说话人名>/
   ```
   系统启动时自动扫描注册。

4. **系统参数** - 编辑 `config/settings.yaml` 调整 VAD、ASR、意图识别等参数。

### 运行

```bash
python main.py
```

启动后：
- API 服务: `http://localhost:8000`
- Dashboard: `http://localhost:8000/dashboard`
- WebSocket: `ws://localhost:8000/api/v1/ws/state`

## 目录结构

```
AlwaysListening/
├── main.py                  # 主入口 - 系统编排器
├── requirements.txt         # Python 依赖
├── config/
│   ├── settings.yaml        # 系统参数 (音频/VAD/ASR/意图/状态机)
│   ├── models.yaml          # LLM 模型配置
│   └── ai_assistants.yaml   # AI 助手配置
├── core/
│   ├── audio_capture.py     # 音频采集 + VAD
│   ├── asr_worker.py        # ASR 语音转文字
│   ├── speaker_id.py        # WeSpeaker 声纹识别
│   ├── dedup_clean.py       # 去重与清洗
│   ├── intent_engine.py     # LLM 意图识别
│   ├── state_machine.py     # 对话状态机
│   └── ai_action.py         # AI 行为推荐 + Webhook
├── api/
│   ├── server.py            # FastAPI 服务创建
│   ├── dashboard.html       # Web 监控面板
│   ├── webhooks.py          # Webhook 测试端点
│   └── routes/
│       ├── dialogues.py     # 对话查询接口
│       ├── segments.py      # 语音片段接口
│       ├── state.py         # 系统状态接口
│       ├── users.py         # 用户管理接口
│       ├── ai_speak.py      # AI 说话注入接口
│       ├── user_speak.py    # 用户文字输入接口
│       └── ws.py            # WebSocket 实时推送
├── storage/
│   ├── database.py          # SQLite 数据库操作
│   └── models.py            # Pydantic 数据模型
├── utils/
│   ├── config_loader.py     # YAML 配置加载器
│   ├── llm_client.py        # LLM 统一客户端
│   └── logger.py            # 日志模块
├── tools/
│   ├── ai_test_bot.py       # AI 助手测试程序 (外部模拟器)
│   └── vad_tuner.py         # VAD 参数自动调优脚本
├── docs/
│   ├── API.md               # API 接口文档
│   └── plan.md              # 开发规划
├── data/
│   └── voice_intent.sqlite3 # SQLite 数据库
└── speaker_files/
    └── speaker_raw_files/   # 声纹注册音频文件
        ├── 张浩然/
        ├── 李嘉梁/
        └── ...
```

## API 概览

| 方法 | 端点 | 说明 |
|------|------|------|
| GET | /health | 健康检查 |
| GET | /api/v1/segments | 查询语音片段 |
| GET | /api/v1/dialogues | 查询对话组 |
| GET | /api/v1/dialogues/{group_id}/context | 对话上下文 |
| GET | /api/v1/state | 系统状态总览 |
| GET | /api/v1/users | 用户列表 |
| POST | /api/v1/users | 注册用户 |
| PUT | /api/v1/users/{user_id}/voiceprint | 上传声纹 |
| POST | /api/v1/ai-assistants | 注册 AI 助手 |
| POST | /api/v1/ai-speak | AI 说话注入 |
| POST | /api/v1/user-speak | 用户文字输入 |
| POST | /api/v1/webhook/test | Webhook 测试 |
| WS | /api/v1/ws/state | 实时状态推送 |

详细文档: [docs/API.md](docs/API.md)

## 工具

### AI 助手测试程序

模拟外部 AI 助手，通过 API 接口与系统交互:

```bash
python tools/ai_test_bot.py --api-url http://localhost:8000 --port 8080 --ai-id ai_001 --model qwen3-1.7b-local
```

### VAD 参数调优

交互式分析环境噪声，推荐最佳 VAD 参数:

```bash
python tools/vad_tuner.py --duration 5    # 交互式调优
python tools/vad_tuner.py --write          # 自动写入配置
```

## 外部 AI 助手接入

1. 在 `config/ai_assistants.yaml` 中注册 AI 助手
2. 实现 Webhook 接收端点（接收 POST 请求）
3. 收到触发后，调用 `GET /api/v1/dialogues/{group_id}/context` 获取上下文
4. 调用 LLM 生成回复
5. 通过 `POST /api/v1/ai-speak` 注入回复

参考实现: `tools/ai_test_bot.py`

## 数据库表结构

| 表 | 说明 |
|---|------|
| registered_users | 注册用户（人类 + AI） |
| audio_segments | 语音片段（含 group_id 关联） |
| dialogue_groups | 对话组 |
| user_states | 用户状态 |
| ai_actions | AI 行为推荐记录 |

## 配置说明

### VAD 参数 (`config/settings.yaml` → `vad`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| min_silence_len | 0.4 | 静音判断片段时长(秒) |
| is_silence_threshold | 280 | 静音能量阈值 |
| required_silence_times | 20 | 连续静音块数判定 |
| audio_min_energy_threshold | 40 | 最小有效音频能量 |
| bandpass_lowcut | 250 | 带通滤波低频(Hz) |
| bandpass_highcut | 3400 | 带通滤波高频(Hz) |

### 意图识别 (`config/settings.yaml` → `intent`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| default_model | qwen2.5-qwq-turbo-openrouter | 使用的 LLM 模型 |
| context_in_group | 8 | 对话组内上下文条数 |
| context_out_group | 3 | 对话组外上下文条数 |

## License

Private Project
