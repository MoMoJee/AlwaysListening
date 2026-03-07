# MOMOJEE Project Architecture & Components Analysis

## Project Overview
MOMOJEE is a sophisticated voice-enabled AI assistant system with the following key capabilities:
- Real-time voice recognition and processing (ASR)
- Speaker identification and tracking
- Conversation state management (waiting, active, suspended)
- LLM integration (OpenRouter, Ollama, DeepSeek APIs)
- Advanced tool management and parameter processing
- Context optimization and intelligent conversation management

---

## 1. DATABASE SCHEMA (asr_results_db.py)

### Main Table: `asr_result`
| Field | Type | Purpose |
|-------|------|---------|
| id | INTEGER PRIMARY KEY | Auto-increment ID |
| wav_path | TEXT | Audio file path |
| speaker | TEXT | Identified speaker name |
| text | TEXT | Initial speech recognition output |
| timestamp | INTEGER | Unix timestamp (seconds) |
| delta_time | INTEGER | Time difference from previous record (seconds) |
| optimized | INTEGER | Processing status (0=unprocessed, 1=optimized) |
| dg_processed | INTEGER | Degraded processing flag |
| dg_details | TEXT | Degradation processing details |
| valid | INTEGER | Validity status (NULL=unprocessed, 1=valid, 0=invalid) |
| optimized_text | TEXT | LLM-optimized/corrected text |
| group_id | INTEGER | Conversation group/session ID |
| group_name | TEXT | Conversation group name |
| is_talking_to_me | INTEGER | Whether user is addressing the AI agent |

### Key Helper Functions:
- **init_db()** - Initializes database and table
- **get_last_record_timestamp()** - Gets last record timestamp for delta_time calculation
- **insert_asr_result(wav_path, text)** - Inserts raw ASR result
- **get_unoptimized_results(limit)** - Retrieves unprocessed records for batch optimization
- **update_optimized_info(id, ...)** - Updates any field(s) after processing
- **query_by_group_id(gid)** - Groups records by conversation session
- **query_by_time_range(start_ts, end_ts)** - Time-based queries
- **delete_by_group_id/validity/optimized** - Cleanup functions

---

## 2. SPEAKER DETECTION (SpeakerDetector.py)

### Architecture
Uses [WeSpeaker](https://github.com/wenet-e2e/wespeaker) - Chinese speaker identification model

### Class: `SpeakerDetector`
```python
__init__(min_new_speaker_confidence: float = 0.5)
- Loads pre-trained Chinese speaker verification model
- Sets device to CPU
- Auto-registers speakers from speaker_files/speaker_raw_files directory structure
- Each speaker folder name = speaker ID, .wav files = training data
```

### Key Methods:
1. **_init_register_by_dir()** - Auto-discovers and registers speakers from filesystem
   - Scans speaker_files/speaker_raw_files/{speaker_name}/*.wav
   - Validates new speakers have low confidence with existing speakers (min_new_speaker_confidence threshold)
   
2. **detect_speaker(speaker_file_path, confidence_threshold)** - Main detection method
   - Returns speaker name if confidence > threshold
   - Returns None if uncertain
   - Recommended thresholds: 0.6-0.8

3. **add_speaker(speaker_name, speaker_file_path)** - Manual speaker registration

4. **count_speaker_and_divide()** - TODO: Plan to separate multiple speakers in one audio segment

### Current Limitation:
- Assumes only one speaker per audio segment
- Uses first registered audio file for speaker verification

---

## 3. CONVERSATION MANAGEMENT (chatter.py)

### Class: `Chatter` - Advanced session management system

#### Initialization Parameters:
- `default_model_cfg_key/default_model_cfg` - LLM configuration
- `default_tool_cfg_key/default_tool_cfg` - Tool configuration
- `fallback_pricing` - Pricing table for cost estimation
- `max_history_turns` - Context history control (0=unlimited)
- `optimize_config` - OptimizeConfig instance
- `token_counter` - Custom token estimation function
- `autosave_enabled` - Automatic snapshot saving
- `autosave_dir` - Snapshot directory path
- `autosave_mode` - "per_event" saves pre/post each interaction

#### Session Management:
1. **start_session(system_prompt, model_cfg_key, tool_cfg_key, session_id)**
   - Creates new session with unique UUID
   - Initializes history with system prompt
   - Calculates baseline token estimate
   - Returns session_id

2. **send(session_id, user_text, tool_choice, return_message_only, **kwargs)**
   - Main interaction method
   - Pre-send context optimization (checks if tokens exceed threshold)
   - LLM API call with optional tool use
   - Post-response token counting and cost calculation
   - Auto-saves before/after (if enabled)
   - Returns: (reply_text, {usage, cost, tool_calls, pricing_snapshot})

3. **get_llm_messages(session_id)** - Gets messages ready for model sending

4. **end_session(session_id)** - Closes session

#### History Management:
- **list_history()** - Query with filters (role, content contains, regex, time range)
- **delete_by_index(indices, backup=True)** - Remove messages
- **replace_by_index(index, new_message, backup=True)** - Edit messages
- **insert_at(index, message, backup=True)** - Insert messages

#### Context Optimization (OptimizeConfig):
- **context_threshold_ratio**: 0.8 (trigger optimization at 80% of max tokens)
- **context_lower_ratio**: 0.6 (target rollback at 60% of max tokens)
- **optimize_strategy**: "summarize_oldest_span" (compress oldest, shrink longest, or delete)
- **optimize_cooldown_turns**: 1 (min turns between optimizations)
- **summary_max_tokens**: 300 (target summary length)
- **summary_style**: "concise" or "bullets"

#### Backup & Import/Export:
- **save_session(session_id, file_path)** - Saves full session snapshot with metadata
- **import_session_snapshot()** - Restores complete session from JSON file
- **import_history_generic()** - Imports plain LLM message arrays
- **export_history_to_json()** - Exports as standard LLM messages format

#### Pricing & Cost Tracking:
- Extracts pricing from model config ("pricing" field)
- Calculates cost = (prompt_tokens × input_price) + (completion_tokens × output_price)
- Tracks total session cost and per-turn costs
- Supports cached token pricing (prompt_cached_tokens)

---

## 4. LISTENER/VOICE PROCESSING (listener.py)

### Class: `Listener` - Intelligent audio processing pipeline

#### Processing State Machine:
```
IDLE_WAITING         -> No unprocessed data
IDLE_PROCESSING_OLD  -> Processing backfill degraded data
NORMAL_PROCESSING    -> Smooth real-time processing
BUSY_DEGRADING       -> High backlog, degraded processing mode
```

#### State Thresholds:
- `max_unoptimized_age_sec`: 5 (triggers degraded if oldest unprocessed > 5s old)
- `max_unoptimized_count`: 30 (triggers degraded if > 30 unprocessed records)
- `back_to_normal_queue_len`: 10 (returns to normal when backlog < 10)
- `idle_check_sec`: 5 (checks for idle state every 5s)
- `max_backfill_once`: 1 (backfills 1 record at a time)

#### Model Selection:
- `light_model_key`: "qwen2.5:0.5b-instruct-fp16-ollama" (fast, low resource)
- `medium_light_model_key`: "qwen3:1.7b-ollama"
- `heavy_model_key`: "deepseek-chat-api" (full power)

#### Processing Pipeline:
1. **detect_and_mark_speaker()** - Identifies speaker using SpeakerDetector
2. **detect_and_mark_validity()** - Validates if text is meaningful or noise
   - Fast fallback logic: removes 嗯/啊/呃 (filler words)
   - Optional LLM validation for edge cases
3. **detect_and_mark_group()** - Groups related utterances into conversations
4. **optimise_text()** - LLM-based text correction from speech recognition errors
5. **detect_is_calling()** - Determines if user is addressing the AI agent

#### Key Methods for detect_is_calling:
- Checks for agent names in awaking_words_prefix_list (你好, hello, etc.)
- Combines with agent_name_list (小智, 小志)
- Uses LLM as fallback for uncertain cases

#### Helper Methods:
- `_is_record_valid(record_id)` - SQL validity check
- `_get_record_by_id(record_id)` - Retrieves full record
- `_get_context_records(record_id, context_size=10)` - Gets surrounding utterances
- `_get_recent_groups(limit=5, before_record_id=None)` - Gets active conversation groups
- `_get_next_group_id()` - Generates new group IDs
- `_fallback_validity_check(text)` - Fast regex-based meaningfulness check

---

## 5. CONVERSATION STATE DETECTION (CallDetector.py)

### State Machine:
```
WAITING_WAKEUP ──────────────> IN_CONVERSATION ───────────────> WAITING_WAKEUP
                   (wakeup)                       (goodbye)     
                                    ↓
                          CONVERSATION_SUSPENDED
                                    ↓
                     (resume / goodbye)
```

### Classes:

#### StateTransitionDetector (Base)
- Loads learned transition rules from learning_db
- Uses LLM+tools for state transition detection
- Maintains confidence scores for decisions

#### WakeupTransitionDetector
- Detects wake-up triggers (checking awaking_words + agent names)
- Uses light_model for efficiency
- Returns TransitionResult with new state + confidence

#### ConversationTransitionDetector
- Monitors ongoing conversation for termination/pause signals
- Provides conversation context to LLM
- Detects: CONTINUE → END_CONVERSATION or SUSPEND

#### SuspendedTransitionDetector
- Monitors paused conversations
- Can resume or terminate
- Uses conversation history before suspension

### Key Method:
**detect_transition(record, context)** → TransitionResult
- record: current utterance data
- context: recent conversation history
- Returns: (new_state, confidence, reasoning, transition_type)

### Learning System:
- Stores learned patterns in learning_db
- Can extract instructions from conversations
- Updates transition rules based on successful patterns

---

## 6. LLM INTEGRATION (utils.py - Responsor class)

### Class: `Responsor` - LLM interface for single API calls
**NOT for session management - use Chatter for that**

#### Supported LLMs:
- OpenAI-compatible APIs (OpenRouter, DeepSeek, etc.)
- Ollama (local models via ollama Python package)

#### Initialization:
```python
Responsor(
    model_cfg_key="model_name",  # or model_cfg={}
    tool_cfg_key="tools_name",   # optional
    tool_cfg={}                  # optional
)
```

#### Model Config Format (STD_MODEL_CFG):
```python
{
    "api_key": str | None | False,  # API key or local indicator
    "base_url": str,                # API endpoint
    "model": str,                   # Model name/ID
    "description": str,             # Human description
    "tool_use": bool,               # Supports function calling
    "vision": bool,                 # Supports image input
    "std": str,                     # Standard (openai, ollama, etc.)
    "temperature": float,           # Sampling temperature
    "max_tokens": int,              # Max output tokens
    "top_p": float,                 # Nucleus sampling
    "frequency_penalty": float,     # Penalizes repetition
    "presence_penalty": float,      # Penalizes topic shifts
    "stop": list,                   # Stop sequences
    "pricing": {                    # Optional pricing
        "input": float,             # $ per 1M input tokens
        "output": float             # $ per 1M output tokens
    }
}
```

#### Configuration Sources:
1. **Config files**: datasets/modelCfg.json & datasets/toolsCfg.json
2. **Direct dict**: Pass model_cfg/tool_cfg directly

#### Tool Config Format:
```python
{
    "tools_name": str,              # "Calculator", etc.
    "tools_description": str,       # Purpose description
    "tools_prompt": {"role": "system", "content": str},  # System prompt
    "tools": [                      # OpenAI function schema array
        {
            "type": "function",
            "function": {
                "name": str,
                "description": str,
                "parameters": {...}  # JSON Schema
            }
        }
    ]
}
```

#### Methods:
- `get_response(messages, **kwargs)` - Main API call
- Handles retries for LLM and tool call errors
- Returns response object with .choices[0].message (OpenAI format)

#### Locking (for Ollama):
- Thread-level: `_ollama_lock` for process-local mutual exclusion
- File-level: Cross-process lock via `_FileLock` (cross-platform)
- Prevents concurrent Ollama requests that could hang

---

## 7. TOOL SYSTEM

### tool_base.py - Minimal Base Classes
```python
class ToolBase:
    def call(self, params: dict) -> dict | str
        # Implement in subclasses
        
class ToolRegistry:
    def register(self, name: str, tool_instance: ToolBase)
    def get(self, name: str) -> ToolBase | None
    def list_tools() -> list
```

### tool_registry.py - Advanced Tool Discovery & Metadata
```python
class ToolMetadata:
    name, description, category, version, author
    requires_auth, requires_network, is_destructive
    max_execution_time, dependencies, examples

class ToolRegistry:
    - register_tool(func, metadata, schema)
    - auto_discover_tools(package_paths)
    - get_available_tools(category, requires_auth)
    - get_tool_schema(tool_name)
    
@tool(decorator)  # For marking functions as tools
```

### enhanced_tool_manager.py - Full Pipeline
```python
class EnhancedToolManager:
    - discover_and_register_tools()
    - analyze_user_intent(user_input) → recommended_tools
    - create_execution_plan(user_input) → ToolCallPlan
    - execute_tool_call(call) → ToolCall (with result/error)
    - execute_plan(plan) → List[ToolCall]
    - smart_tool_suggestion() → Using history patterns
    - get_tool_documentation(tool_name)
    
class ToolCall:
    id, tool_name, raw_input, extracted_params
    validated_params, status, result, error, execution_time

class ToolCallPlan:
    calls: List[ToolCall]
    execution_strategy: "sequential" | "parallel" | "conditional"
    dependencies: Dict[str, List[str]]
```

---

## 8. PARAMETER PROCESSING (parameter_processor.py)

### ParameterExtractor
- Extracts parameters from natural language using patterns
- Recognizes: emails, URLs, phones, dates, numbers, file paths
- Supports name-matching, type pattern extraction, context analysis

### ParameterValidator
- Validates parameter types against JSON schema
- Enforces min/max/enum constraints
- Converts types (str→int, etc.)
- Raises errors for missing required parameters

### ParameterSuggester
- Suggests missing parameters
- Provides value recommendations from enum, context, common values
- Useful for LLM-driven parameter completion

---

## 9. LOGGING SYSTEM (logger.py)

### ProjectLogger - Singleton with multi-handler support
```python
Features:
- File handler: Rotating logs (1MB per file, 10 backups max)
- Console handler: Stdout with message formatting
- Concurrent safe: ConcurrentRotatingFileHandler
- Auto project root detection: Finds .git, requirements.txt, setup.py

Methods:
- debug(), info(), warning(), error(), critical()
- debug_with_stack(), etc. - Include full call stack
- log_call_chain(depth) - Show call chain at specified depth
- exception() - Auto-includes exception info
- set_console_level(), set_file_level()

Format:
File:    "%(asctime)s | %(levelname)-8s | %(source_path)s | %(funcName)s:%(lineno)d | %(message)s"
Console: "%(asctime)s | %(levelname)-8s | %(source_path)s | %(message)s"
```

---

## 10. APPLICATION ENTRY POINT (app.py)

Currently minimal/stub implementation. Contains:
- MODEL_CONFIG with DeepSeek API settings
- CALCULATOR_TOOLS definition (example tool)
- MainAIController class (orchestration skeleton)
- Tool registry management

**TODO**: Full integration of all components

---

## Architecture Diagram

```
┌─────────────────────────────────────────────────────────────┐
│                    VOICE INPUT → ASR                        │
└────────────────────────────┬────────────────────────────────┘
                             ↓
                  ┌──────────────────────┐
                  │  ASR Results DB      │
                  │  (asr_results)       │
                  └──────────┬───────────┘
                             ↓
         ┌───────────────────────────────────────┐
         │        LISTENER PIPELINE              │
         ├───────────────────────────────────────┤
         │ 1. Speaker Detection (SpeakerDetector)│
         │ 2. Validity Check (LLM/Fallback)     │
         │ 3. Text Grouping/Context             │
         │ 4. Text Optimization (LLM)           │
         │ 5. Calling Detection (CallDetector)   │
         └───────────────────────────┬───────────┘
                                     ↓
                   ┌───────────────────────────┐
                   │ State Transition Detector │
                   │ (Conversation States)     │
                   └────────────┬──────────────┘
                                ↓
              ┌──────────────────────────────────┐
              │  CHATTER (Session Management)    │
              ├──────────────────────────────────┤
              │ - Session State                  │
              │ - History Management             │
              │ - Context Optimization           │
              │ - Cost Tracking                  │
              └────────────┬─────────────────────┘
                           ↓
           ┌───────────────────────────────────┐
           │  RESPONSOR (LLM Interface)        │
           ├───────────────────────────────────┤
           │ - OpenAI/OpenRouter API           │
           │ - Ollama (Local)                  │
           │ - Tool Use Support                │
           │ - Retry Logic                     │
           └───────────────────────────┬───────┘
                                       ↓
                  ┌────────────────────────────────┐
                  │  TOOL SYSTEM                   │
                  ├────────────────────────────────┤
                  │ - Tool Discovery               │
                  │ - Parameter Extraction         │
                  │ - Secure Execution             │
                  │ - Result Collection            │
                  └────────────────────────────────┘
```

---

## Key Design Patterns

1. **Singleton Logger** - Global logging across system
2. **Thread/Process Locks** - Safe concurrent operation (Ollama)
3. **State Machine** - Conversation states with learnable transitions
4. **Context Optimization** - Token-aware history compression
5. **Pluggable Tools** - Registry-based dynamic tool discovery
6. **Multi-config System** - JSON files for models/tools
7. **Fallback Logic** - Fast rules when LLM unavailable

---

## Configuration Files Required

1. `datasets/modelCfg.json` - Model configurations indexed by key
2. `datasets/toolsCfg.json` - Tool configurations indexed by key
3. `speaker_files/speaker_raw_files/{speaker_name}/*.wav` - Speaker samples

Example modelCfg.json:
```json
{
    "deepseek-chat-api": {
        "api_key": "sk-...",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "temperature": 0.1,
        "max_tokens": 2000,
        "tool_use": true,
        "vision": false,
        "std": "openai",
        "pricing": {
            "input": 0.14,
            "output": 0.28
        }
    },
    "qwen2.5:0.5b-instruct-fp16-ollama": {
        "api_key": false,
        "base_url": "http://localhost:11434",
        "model": "qwen2.5:0.5b-instruct-fp16",
        "std": "ollama",
        "tool_use": true
    }
}
```
