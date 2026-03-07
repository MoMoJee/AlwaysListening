"""
ASR Worker 模块 - Phase 2
负责语音转文字，支持本地 SenseVoice 和云端 API 双 Provider
独立进程运行，通过 multiprocessing.Queue 与主进程通信
参考: SenseVoice-main/listenerProMax.py 的 ASRRecognizer
"""

import os
import requests
from multiprocessing import Queue
from typing import Optional

from utils.logger import logger


class ASRWorker:
    """
    语音转文字工作器
    支持:
      - sensevoice: 本地 FunASR SenseVoiceSmall 模型
      - cloud_api:  云端 HTTP POST 接口
    """

    def __init__(self, config: dict):
        """
        Args:
            config: ConfigLoader.settings，包含 asr section
        """
        asr_cfg = config.get("asr", {})
        self.provider = asr_cfg.get("provider", "sensevoice")

        # SenseVoice 本地配置
        sv_cfg = asr_cfg.get("sensevoice", {})
        self.sv_model_name = sv_cfg.get("model", "iic/SenseVoiceSmall")
        self.sv_vad_model = sv_cfg.get("vad_model", "fsmn-vad")
        self.sv_device = sv_cfg.get("device", "cuda:0")
        self.sv_vad_max_seg = sv_cfg.get("vad_max_single_segment_time", 30000)
        self.sv_batch_size_s = sv_cfg.get("batch_size_s", 60)
        self.sv_merge_vad = sv_cfg.get("merge_vad", True)
        self.sv_merge_length_s = sv_cfg.get("merge_length_s", 15)
        self.sv_language = sv_cfg.get("language", "auto")
        self.sv_use_itn = sv_cfg.get("use_itn", True)

        # 云端 API 配置
        cloud_cfg = asr_cfg.get("cloud_api", {})
        self.cloud_base_url = cloud_cfg.get("base_url", "")
        self.cloud_endpoint = cloud_cfg.get("endpoint", "/api/agent/speech-to-text/")
        self.cloud_timeout = cloud_cfg.get("timeout", 30)

        self._model = None  # 延迟加载

    def _load_sensevoice_model(self):
        """加载本地 SenseVoice 模型（仅在 sensevoice provider 下调用）"""
        import utils.audio_compat  # noqa: F401 — patch torchaudio
        from funasr import AutoModel
        logger.info(f"正在加载 SenseVoice 模型: {self.sv_model_name} on {self.sv_device}")
        self._model = AutoModel(
            model=self.sv_model_name,
            trust_remote_code=True,
            remote_code="./model.py",
            vad_model=self.sv_vad_model,
            vad_kwargs={"max_single_segment_time": self.sv_vad_max_seg},
            device=self.sv_device,
        )
        logger.info("SenseVoice 模型加载完成")

    def recognize_sensevoice(self, wav_path: str) -> Optional[str]:
        """使用本地 SenseVoice 模型转写"""
        if self._model is None:
            self._load_sensevoice_model()

        from funasr.utils.postprocess_utils import rich_transcription_postprocess
        res = self._model.generate(
            input=wav_path,
            cache={},
            language=self.sv_language,
            use_itn=self.sv_use_itn,
            batch_size_s=self.sv_batch_size_s,
            merge_vad=self.sv_merge_vad,
            merge_length_s=self.sv_merge_length_s,
        )
        text = rich_transcription_postprocess(res[0]["text"])
        return text

    def recognize_cloud(self, wav_path: str) -> Optional[str]:
        """使用云端 API 转写"""
        url = f"{self.cloud_base_url}{self.cloud_endpoint}"
        filename = os.path.basename(wav_path)
        try:
            with open(wav_path, "rb") as f:
                resp = requests.post(
                    url,
                    files={"audio": (filename, f, "audio/wav")},
                    timeout=self.cloud_timeout,
                )
            resp.raise_for_status()
            data = resp.json()
            # 兼容多种返回格式
            if isinstance(data, str):
                return data
            if isinstance(data, dict):
                return data.get("text") or data.get("result") or data.get("transcription") or str(data)
            return str(data)
        except Exception as e:
            logger.error(f"云端 ASR 调用失败: {e}")
            return None

    def recognize(self, wav_path: str) -> Optional[str]:
        """根据当前 provider 配置选择转写方式"""
        if self.provider == "sensevoice":
            return self.recognize_sensevoice(wav_path)
        elif self.provider == "cloud_api":
            return self.recognize_cloud(wav_path)
        else:
            logger.error(f"未知 ASR provider: {self.provider}")
            return None

    def worker_loop(self, input_queue: Queue, output_queue: Queue):
        """
        独立进程中运行的工作循环
        消费 input_queue 中的 segment_info dict，转写后放入 output_queue

        input_queue 中的数据格式:
            {"wav_path": str, "start_time": str, "end_time": str, "duration_sec": float}
            或 None (终止信号)

        output_queue 中输出:
            {"wav_path": str, "start_time": str, "end_time": str, "duration_sec": float, "transcript": str}
            或 None (终止信号)
        """
        # 在子进程中预加载模型
        if self.provider == "sensevoice":
            self._load_sensevoice_model()

        logger.info(f"ASR Worker 启动, provider={self.provider}")

        while True:
            segment_info = input_queue.get()
            if segment_info is None:
                logger.info("ASR Worker 收到终止信号")
                output_queue.put(None)
                break

            wav_path = segment_info["wav_path"]
            try:
                text = self.recognize(wav_path)
                if text:
                    segment_info["transcript"] = text
                    logger.info(f"识别: {text[:60]}{'...' if len(text) > 60 else ''}")
                    output_queue.put(segment_info)
                else:
                    logger.warning(f"转写结果为空: {wav_path}")
            except Exception as e:
                logger.error(f"ASR 识别异常: {e}")
