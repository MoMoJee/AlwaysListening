"""
声纹识别模块 - Phase 3
负责说话人识别与注册
参考: MOMOJEE/SpeakerDetector.py
"""

import os
from typing import Dict, List, Optional
from multiprocessing import Queue

from utils.logger import logger


class SpeakerIdentifier:
    """
    声纹识别 - 基于 WeSpeaker
    支持:
      - 从 speaker_files/ 目录自动注册说话人
      - detect_speaker() 识别说话人
      - 独立进程工作循环
    """

    def __init__(self, config: dict):
        """
        Args:
            config: ConfigLoader.settings，包含 speaker_id section
        """
        spk_cfg = config.get("speaker_id", {})
        self.speaker_files_dir = spk_cfg.get("speaker_files_dir", "speaker_files")
        self.speaker_raw_files_dir = os.path.join(self.speaker_files_dir, "speaker_raw_files")
        self.similarity_threshold = spk_cfg.get("similarity_threshold", 0.75)
        self.min_new_speaker_confidence = spk_cfg.get("min_new_speaker_confidence", 0.9)

        self._model = None
        self.all_speakers: Dict[str, List[str]] = {}

    def load_model(self):
        """加载 WeSpeaker 模型并注册已有说话人"""
        import utils.audio_compat  # noqa: F401 — patch torchaudio
        import wespeaker
        logger.info("正在加载 WeSpeaker 声纹识别模型...")
        self._model = wespeaker.load_model('chinese')
        self._model.set_device('cpu')
        logger.info("WeSpeaker 模型加载完成")
        self._register_speakers_from_dir()

    def _register_speakers_from_dir(self):
        """从 speaker_raw_files/ 目录自动注册所有说话人"""
        self.all_speakers.clear()

        if not os.path.exists(self.speaker_raw_files_dir):
            os.makedirs(self.speaker_raw_files_dir, exist_ok=True)
            logger.warning(f"声纹目录不存在，已创建: {self.speaker_raw_files_dir}")
            logger.warning("请在子文件夹中放入各说话人的 WAV 文件（文件夹名 = 说话人名）")
            return

        for speaker_name in os.listdir(self.speaker_raw_files_dir):
            speaker_folder = os.path.join(self.speaker_raw_files_dir, speaker_name)
            if not os.path.isdir(speaker_folder):
                continue

            wav_files = [
                os.path.join(speaker_folder, f)
                for f in os.listdir(speaker_folder)
                if f.lower().endswith('.wav')
            ]

            if not wav_files:
                logger.warning(f"说话人 {speaker_name} 目录下无 WAV 文件，已跳过")
                continue

            self.all_speakers[speaker_name] = wav_files

            # 注册前检查置信度（避免和已注册者过于相似）
            wav_file = wav_files[0]
            if self._check_new_speaker_confidence(speaker_name, wav_file):
                self._model.register(speaker_name, wav_file)
                logger.info(f"已注册说话人: {speaker_name}")
            else:
                logger.warning(f"说话人 {speaker_name} 与已注册者声音过于相似，跳过注册")

        logger.info(f"声纹注册完成，共 {len(self.all_speakers)} 人: {list(self.all_speakers.keys())}")

    def _check_new_speaker_confidence(self, speaker_name: str, wav_path: str) -> bool:
        """注册新说话人前检查：与已注册者的相似度需低于阈值"""
        if not self.all_speakers or len([k for k in self.all_speakers if k != speaker_name]) == 0:
            return True

        result = self._model.recognize(wav_path)
        confidence = result.get("confidence", 0)

        if confidence < self.min_new_speaker_confidence:
            return True
        else:
            logger.warning(
                f"新说话人 {speaker_name} 与 {result.get('name')} 的相似度 {confidence:.2f} "
                f"超过阈值 {self.min_new_speaker_confidence}"
            )
            return False

    def register_speaker(self, speaker_name: str, wav_path: str) -> bool:
        """手动注册一个说话人（供 API 调用）"""
        if self._model is None:
            self.load_model()

        if not os.path.exists(wav_path):
            logger.error(f"注册声纹文件不存在: {wav_path}")
            return False

        if self._check_new_speaker_confidence(speaker_name, wav_path):
            self._model.register(speaker_name, wav_path)
            if speaker_name in self.all_speakers:
                self.all_speakers[speaker_name].append(wav_path)
            else:
                self.all_speakers[speaker_name] = [wav_path]
            logger.info(f"手动注册说话人成功: {speaker_name}")
            return True
        return False

    def detect_speaker(self, wav_path: str) -> tuple[Optional[str], float]:
        """
        识别说话人

        Args:
            wav_path: 音频文件路径

        Returns:
            (speaker_name, confidence) — 未识别到则 speaker_name 为 None
        """
        if self._model is None:
            self.load_model()

        if not self.all_speakers:
            return None, 0.0

        result = self._model.recognize(wav_path)
        name = result.get("name", "")
        confidence = result.get("confidence", 0.0)

        if confidence >= self.similarity_threshold:
            logger.debug(f"识别说话人: {name} (confidence={confidence:.2f})")
            return name, confidence
        else:
            logger.debug(f"未能识别说话人 (best={name}, confidence={confidence:.2f} < {self.similarity_threshold})")
            return None, confidence

    def worker_loop(self, input_queue: Queue, output_queue: Queue):
        """
        独立进程中运行的工作循环
        消费 input_queue 中的 segment_info，识别说话人后放入 output_queue

        input_queue 数据格式:
            {"wav_path": str, ...} 或 None (终止信号)

        output_queue 输出:
            {"wav_path": str, ..., "speaker_id": str|None, "speaker_confidence": float}
            或 None (终止信号)
        """
        self.load_model()
        logger.info("Speaker ID Worker 启动")

        while True:
            segment_info = input_queue.get()
            if segment_info is None:
                logger.info("Speaker ID Worker 收到终止信号")
                output_queue.put(None)
                break

            wav_path = segment_info["wav_path"]
            try:
                speaker_name, confidence = self.detect_speaker(wav_path)
                segment_info["speaker_id"] = speaker_name
                segment_info["speaker_confidence"] = round(confidence, 3)

                if speaker_name:
                    logger.info(f"说话人: {speaker_name} ({confidence:.2f})")
                else:
                    logger.info(f"未知说话人 (best confidence={confidence:.2f})")

                output_queue.put(segment_info)
            except Exception as e:
                logger.error(f"声纹识别异常: {e}")
