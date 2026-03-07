# AlwaysListening Project Exploration

## Directory Structure
Location: `d:\PROJECTS\AlwaysListening\`

### Files Found:
1. **main.py** - Template/placeholder file (PyCharm generated example)
2. **VoiceIntentSystem-SPEC.md** - Complete technical specification
3. **AlwaysListening.code-workspace** - Multi-folder workspace config
4. **.gitignore** - Git ignore patterns
5. **Directories:**
   - `.git/` - Version control
   - `.idea/` - PyCharm IDE config
   - `.venv/` - Python virtual environment
   - `.jbeval/` - JetBrains evaluation cache

## Key Project Details

### System Overview
- **Name:** VoiceIntentSystem - Language: Chinese (语音意图识别系统)
- **Purpose:** 24-hour voice listening and intent recognition subsystem
- **Core Target Audience:** AI Assistant integration with multi-speaker detection

### Workspace Configuration
- **Current workspace:** AlwaysListening folder
- **Related projects:** MOMOJEE, SenseVoice-main (multi-folder setup)
- **Settings:** Empty (default VSCode settings)

### Project Status
- Documentation complete (v1.0)
- MVP phase - no implementation code yet
- Placeholder main.py suggests early stage

## Technical Architecture (from SPEC)

### Core Modules:
1. **Audio Acquisition Layer** - Microphone input, VAD detection
2. **Parallel Processing** - ASR, Speaker ID, Deduplication
3. **Core Processing** - Intent Recognition Engine, State Machine
4. **Storage Layer** - PostgreSQL, Redis, Audio files
5. **API Layer** - REST, WebSocket, Webhook

### Key Features Planned:
- Real-time voice monitoring
- Speaker identification (voiceprint)
- Intent classification (question/statement/greeting/command/ambient)
- Multi-user dialogue grouping
- AI assistant callback mechanism
- State machine for conversation tracking

### MVP Requirements:
- Single microphone
- 2 registered human users + 1 AI
- Local Ollama for inference
- Target: ≤5 second end-to-end latency

### Technology Stack Recommended:
- ASR: Faster-Whisper (local) or OpenAI API
- Speaker ID: pyannote.audio
- LLM: Ollama (local)
- Message Queue: asyncio.Queue
- Database: PostgreSQL (or SQLite for MVP)
- Cache: Redis
- Framework: FastAPI
