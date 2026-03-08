"""
VoiceIntentSystem - 语音意图识别系统
主入口: 初始化各模块，启动完整数据流管线

数据流:
  mic → audio_segment_queue → [ASR Worker] → asr_output_queue
                                             → [Speaker ID Worker] → speaker_output_queue
  speaker_output_queue → [Dedup/Clean + Intent Engine] → intent_queue
  intent_queue → [State Machine] → action_queue → [AI Action + Webhook]
                                                 → [WebSocket Push]

进程/协程混合模型:
  - ASR 推理: 独立进程（CUDA 隔离）
  - Speaker ID: 独立进程（CUDA 隔离）
  - 音频采集: 独立进程（sounddevice callback）
  - 意图引擎/状态机/AI Action/API: 主进程 asyncio 协程
"""

import sys
import os
import signal
import asyncio
import threading
import uuid
from multiprocessing import Process, Queue as MPQueue
from datetime import datetime

# 确保项目根目录在 sys.path 中
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from utils.logger import logger
from utils.config_loader import ConfigLoader
from utils.llm_client import LLMClient
from storage.database import Database
from core.audio_capture import AudioRecorder
from core.asr_worker import ASRWorker
from core.speaker_id import SpeakerIdentifier
from core.dedup_clean import DedupCleaner
from core.intent_engine import IntentEngine
from core.state_machine import StateMachine
from core.ai_action import AIActionRecommender
from api.routes.ws import WebSocketManager


# ============ 进程入口函数 ============

def _audio_process(config_dict: dict, output_queue: MPQueue):
    """音频采集独立进程"""
    recorder = AudioRecorder(config_dict)
    recorder.listen_and_record(output_queue)


def _asr_process(config_dict: dict, input_queue: MPQueue, output_queue: MPQueue):
    """ASR 转写独立进程"""
    worker = ASRWorker(config_dict)
    worker.worker_loop(input_queue, output_queue)


def _speaker_process(config_dict: dict, input_queue: MPQueue, output_queue: MPQueue):
    """声纹识别独立进程"""
    identifier = SpeakerIdentifier(config_dict)
    identifier.worker_loop(input_queue, output_queue)


# ============ asyncio 桥接 ============

async def _queue_bridge(mp_queue: MPQueue, callback, loop: asyncio.AbstractEventLoop):
    """
    将 multiprocessing.Queue 桥接到 asyncio 事件循环
    在线程池中阻塞读取 mp_queue，然后在 asyncio 中调用 callback
    """
    while True:
        data = await loop.run_in_executor(None, mp_queue.get)
        if data is None:
            logger.info("队列桥接收到终止信号")
            break
        await callback(data)


class SystemOrchestrator:
    """系统编排器 - 管理全部模块生命周期"""

    def __init__(self):
        self._config: ConfigLoader = None
        self._db: Database = None
        self._llm: LLMClient = None


        # 核心模块
        self._dedup: DedupCleaner = None
        self._intent_engine: IntentEngine = None
        self._state_machine: StateMachine = None
        self._ai_recommender: AIActionRecommender = None
        self._ws_manager: WebSocketManager = None

        # 进程间队列
        self._audio_queue: MPQueue = None      # 音频采集 → ASR
        self._asr_queue: MPQueue = None        # ASR → Speaker ID
        self._speaker_queue: MPQueue = None    # Speaker ID → 意图引擎
        self._intent_queue: MPQueue = None     # 意图引擎 → 状态机 (不用，走内存)
        self._action_queue: MPQueue = None     # 状态机 → AI Action (不用，走内存)

        # 子进程
        self._processes: list = []
        self._shutting_down = False

    def init(self):
        """Phase 0: 初始化基础设施"""
        logger.info("=" * 50)
        logger.info("VoiceIntentSystem 启动")
        logger.info("=" * 50)

        # 1. 配置
        logger.info("正在加载配置...")
        self._config = ConfigLoader()
        logger.info(f"ASR Provider: {self._config.get('asr', 'provider')}")
        logger.info(f"AI 助手数量: {len(self._config.get_ai_assistants())}")

        # 2. 数据库
        logger.info("正在初始化数据库...")
        db_path = self._config.get("database", "path", "data/voice_intent.sqlite3")
        self._db = Database(db_path)
        self._db.init_db()

        # 3. LLM 客户端
        logger.info("正在初始化 LLM 客户端...")
        self._llm = LLMClient(self._config)

        # 4. 核心模块
        logger.info("正在初始化核心模块...")
        self._dedup = DedupCleaner(self._config.settings)
        self._intent_engine = IntentEngine(
            config=self._config.settings,
            llm_client=self._llm,
            database=self._db,
            config_loader=self._config,
        )
        self._state_machine = StateMachine(self._config.settings, self._db)
        self._ai_recommender = AIActionRecommender(
            config=self._config.settings,
            database=self._db,
            ai_assistants=self._config.get_ai_assistants(),
        )
        self._ws_manager = WebSocketManager()

        # 5. 自动同步声纹目录中的说话人到 registered_users 表
        self._sync_speaker_files_to_db()

        # 6. 进程间队列
        self._audio_queue = MPQueue(maxsize=100)
        self._asr_queue = MPQueue(maxsize=100)
        self._speaker_queue = MPQueue(maxsize=100)

        logger.info("基础设施初始化完成")

    def _sync_speaker_files_to_db(self):
        """将 speaker_files/speaker_raw_files/ 下的说话人同步注册到数据库"""
        spk_cfg = self._config.get("speaker_id", default={})
        speaker_dir = spk_cfg.get("speaker_files_dir", "speaker_files") if isinstance(spk_cfg, dict) else "speaker_files"
        raw_dir = os.path.join(speaker_dir, "speaker_raw_files")

        if not os.path.isdir(raw_dir):
            logger.info(f"声纹目录不存在，跳过用户同步: {raw_dir}")
            return

        synced = 0
        for name in os.listdir(raw_dir):
            folder = os.path.join(raw_dir, name)
            if not os.path.isdir(folder):
                continue

            existing = self._db.get_user(name)
            if existing:
                continue

            has_wav = any(f.lower().endswith('.wav') for f in os.listdir(folder))
            self._db.insert_user(user_id=name, name=name, user_type="human")
            if has_wav:
                self._db.update_user_voiceprint(name, features=[])
            synced += 1
            logger.info(f"自动注册声纹用户: {name} (voiceprint={'已注册' if has_wav else '无文件'})")

        if synced:
            logger.info(f"声纹用户同步完成: 新增 {synced} 人")
        else:
            logger.info("声纹用户同步: 无新增用户")

    def _start_processes(self):
        """启动独立进程: 音频采集、ASR、声纹识别"""
        config_dict = self._config.settings

        # 音频采集进程
        p_audio = Process(
            target=_audio_process,
            args=(config_dict, self._audio_queue),
            name="AudioCapture",
            daemon=True,
        )

        # ASR 进程
        p_asr = Process(
            target=_asr_process,
            args=(config_dict, self._audio_queue, self._asr_queue),
            name="ASRWorker",
            daemon=True,
        )

        # 声纹识别进程
        p_speaker = Process(
            target=_speaker_process,
            args=(config_dict, self._asr_queue, self._speaker_queue),
            name="SpeakerID",
            daemon=True,
        )

        self._processes = [p_audio, p_asr, p_speaker]

        for p in self._processes:
            p.start()
            logger.info(f"进程启动: {p.name} (PID={p.pid})")

    async def _process_speaker_output(self, segment_info: dict):
        """
        处理声纹识别后的数据:
        去重清洗 → 意图识别 → 状态机 → AI 行为推荐 → WebSocket 推送
        """
        transcript = segment_info.get("transcript", "")
        speaker_id = segment_info.get("speaker_id")
        start_time = segment_info.get("start_time", "")

        segment_id = f"seg_{uuid.uuid4().hex[:8]}"
        segment_info["segment_id"] = segment_id

        # 1. 去重检查（在插入 DB 之前执行，避免和自己比较导致 100% 重复）
        is_dup = False
        recent = self._db.get_recent_segments(limit=10)
        if self._dedup.is_duplicate(transcript, speaker_id, start_time, recent):
            logger.debug(f"去重跳过: {transcript[:30]}")
            is_dup = True

        # 2. 清洗检查
        is_valid = self._dedup.is_valid_text(transcript)

        # 写入数据库（所有片段都入库，重复的标记 is_duplicate）
        self._db.insert_segment(
            segment_id=segment_id,
            start_time=start_time,
            end_time=segment_info.get("end_time", ""),
            duration_sec=segment_info.get("duration_sec", 0),
            audio_path=segment_info.get("wav_path", ""),
            transcript=transcript,
            speaker_id=speaker_id,
            confidence=segment_info.get("speaker_confidence"),
        )
        if is_dup:
            self._db.update_segment(segment_id, is_duplicate=1)

        # 推送新片段事件
        await self._ws_manager.broadcast("new_segment", {
            "segment_id": segment_id,
            "speaker_id": speaker_id,
            "transcript": transcript,
            "start_time": start_time,
        })

        # 重复或无效文本直接返回，不进入后续意图分析
        if is_dup:
            return
        if not is_valid:
            logger.debug(f"清洗跳过: {transcript[:30]}")
            return

        # unknown_speaker 只做记录，不参与意图识别和状态机
        if not speaker_id:
            logger.debug(f"未识别说话人，仅记录: {transcript[:30]}")
            return

        # 3. 意图识别
        intent_result = self._intent_engine.analyze(segment_info)

        # 推送意图调试信息（无论成功失败，供 Dashboard 查看完整 Prompt）
        debug_info = self._intent_engine._last_debug
        if debug_info:
            await self._ws_manager.broadcast("intent_debug", {
                "segment_id": segment_id,
                "speaker_id": speaker_id,
                "transcript": transcript,
                "messages": debug_info["messages"],
                "response": debug_info["response"],
                "model_key": debug_info["model_key"],
                "parsed": intent_result.model_dump() if intent_result else None,
                "timestamp": datetime.now().isoformat(),
            })

        if not intent_result:
            logger.warning(f"意图分析无结果: {transcript[:30]}")
            return

        intent_dict = intent_result.model_dump()

        # 4. 状态机处理
        state_result = self._state_machine.process(segment_info, intent_dict)
        if not state_result:
            return

        # 推送状态变化
        await self._ws_manager.broadcast("state_change", {
            "group_id": state_result.get("group_id"),
            "speaker_id": speaker_id,
            "speaker_state": state_result.get("speaker_state"),
            "user_states": self._state_machine.get_all_user_states(),
        })

        # 5. AI 行为推荐
        actions = self._ai_recommender.evaluate(state_result)
        respond_actions = [
            a for a in actions if a.get("action") == "respond"
        ]
        if respond_actions:
            await self._ws_manager.broadcast("ai_action", {
                "actions": respond_actions,
                "trigger_transcript": transcript,
            })

    async def _run_pipeline(self):
        """运行主处理管线（asyncio 协程）"""
        loop = asyncio.get_event_loop()

        # 启动状态机超时检查
        self._state_machine.start_timeout_checker()

        # 桥接 speaker_queue → asyncio 回调
        logger.info("数据管线启动，等待语音输入...")
        await _queue_bridge(
            self._speaker_queue,
            self._process_speaker_output,
            loop,
        )

    def _get_app_context(self) -> dict:
        """构建 FastAPI 共享上下文"""
        return {
            "db": self._db,
            "config": self._config,
            "state_machine": self._state_machine,
            "ai_recommender": self._ai_recommender,
            "ws_manager": self._ws_manager,
            "dedup": self._dedup,
            "intent_engine": self._intent_engine,
        }

    async def run(self):
        """主运行入口"""
        import uvicorn

        # 启动独立进程
        self._start_processes()

        # 创建 FastAPI 应用
        from api.server import create_app
        app = create_app(self._get_app_context())

        # 启动 API 服务器（后台任务）
        api_host = self._config.get("api", "host", "0.0.0.0")
        api_port = self._config.get("api", "port", 8000)

        uv_config = uvicorn.Config(
            app, host=api_host, port=api_port,
            log_level="info",
        )
        server = uvicorn.Server(uv_config)

        # 并行运行 API 服务器和数据管线
        logger.info(f"API 服务器启动: http://{api_host}:{api_port}")
        await asyncio.gather(
            server.serve(),
            self._run_pipeline(),
        )

    def shutdown(self):
        """优雅关闭"""
        if self._shutting_down:
            return
        self._shutting_down = True
        logger.info("正在关闭系统...")

        # 停止状态机超时检查
        if self._state_machine:
            self._state_machine.stop_timeout_checker()

        # 向队列发送终止信号
        for q in [self._audio_queue, self._asr_queue, self._speaker_queue]:
            if q:
                try:
                    q.put(None)
                except Exception:
                    pass

        # 等待子进程结束
        for p in self._processes:
            if p.is_alive():
                p.join(timeout=5)
                if p.is_alive():
                    logger.warning(f"进程 {p.name} 未能正常退出，强制终止")
                    p.terminate()

        logger.info("系统已关闭")


def main():
    orchestrator = SystemOrchestrator()
    orchestrator.init()

    # 注册信号处理
    def _signal_handler(sig, frame):
        logger.info(f"收到信号 {sig}，开始关闭...")
        orchestrator.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    try:
        asyncio.run(orchestrator.run())
    except KeyboardInterrupt:
        orchestrator.shutdown()
    except Exception as e:
        logger.error(f"系统异常退出: {e}")
        orchestrator.shutdown()
        raise


if __name__ == "__main__":
    main()

