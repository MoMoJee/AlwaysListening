"""
音频采集模块 - Phase 1
负责麦克风监听、VAD检测、静音分割、录音保存
参考: SenseVoice-main/listenerProMax.py 的 AudioRecorder
"""

import os
import queue as thread_queue
import time
from datetime import datetime
from multiprocessing import Queue

import numpy as np
import sounddevice as sd
import wave
from scipy.signal import butter, lfilter

from utils.logger import logger


class AudioRecorder:
    """音频采集 + VAD + 录音保存"""

    def __init__(self, config: dict):
        """
        Args:
            config: ConfigLoader.settings，包含 audio 和 vad 两个 section
        """
        audio_cfg = config.get("audio", {})
        vad_cfg = config.get("vad", {})

        self.sample_rate = audio_cfg.get("sample_rate", 16000)
        self.channels = audio_cfg.get("channels", 1)
        self.chunk = audio_cfg.get("chunk", 1024)
        self.max_seconds = audio_cfg.get("max_seconds", 20)

        base_save_dir = audio_cfg.get("save_dir", "recordings")
        self.save_dir = f"{base_save_dir}/recordings_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        # VAD 参数
        self.min_silence_len = vad_cfg.get("min_silence_len", 0.4)
        self.is_silence_threshold = vad_cfg.get("is_silence_threshold", 280)
        self.required_silence_times = vad_cfg.get("required_silence_times", 20)
        self.audio_min_energy_threshold = vad_cfg.get("audio_min_energy_threshold", 40)
        self.bandpass_enabled = vad_cfg.get("bandpass_enabled", True)
        self.bandpass_lowcut = vad_cfg.get("bandpass_lowcut", 250)
        self.bandpass_highcut = vad_cfg.get("bandpass_highcut", 3400)

        os.makedirs(self.save_dir, exist_ok=True)
        logger.info(f"AudioRecorder 初始化完成, 录音目录: {self.save_dir}")

    @staticmethod
    def save_wav(frames, sample_rate, path):
        """保存音频帧到 WAV 文件"""
        dir_name = os.path.dirname(path)
        if dir_name and not os.path.exists(dir_name):
            os.makedirs(dir_name, exist_ok=True)
        wf = wave.open(path, 'wb')
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b''.join(frames))
        wf.close()

    @staticmethod
    def detect_silence(audio_data, threshold, min_silence_len, sample_rate):
        """判断尾部一小段音频是否为静音"""
        amplitude = np.frombuffer(b''.join(audio_data), dtype=np.int16)
        abs_amp = np.abs(amplitude)
        step = int(sample_rate * min_silence_len)
        if len(abs_amp) < step:
            return False
        return np.mean(abs_amp[-step:]) < threshold

    def is_effective_audio(self, audio_data):
        """判断整段音频是否有效（带通滤波 + 能量阈值）"""
        amplitude = np.frombuffer(b''.join(audio_data), dtype=np.int16).astype(np.float64)
        if len(amplitude) == 0:
            return False

        if self.bandpass_enabled:
            nyq = 0.5 * self.sample_rate
            low = self.bandpass_lowcut / nyq
            high = self.bandpass_highcut / nyq
            b, a = butter(4, [low, high], btype='band')
            amplitude = lfilter(b, a, amplitude)

        mean_energy = np.mean(np.abs(amplitude))
        return mean_energy > self.audio_min_energy_threshold

    def listen_and_record(self, output_queue: Queue):
        """
        主循环: 监听麦克风，检测静音分段，保存有效录音并把路径+元数据放入队列

        Args:
            output_queue: multiprocessing.Queue, 输出 dict:
                {"wav_path": str, "start_time": str, "end_time": str, "duration_sec": float}
        """
        q = thread_queue.Queue()
        recording = []
        start_time = None
        current_file_idx = 0
        silence_count = 0

        def callback(indata, frames, time_info, status):
            q.put(indata.copy())

        logger.info("开始监听麦克风，按 Ctrl+C 退出")
        try:
            with sd.InputStream(samplerate=self.sample_rate, channels=self.channels,
                                dtype='int16', callback=callback, blocksize=self.chunk):
                while True:
                    if start_time is None:
                        start_time = time.time()

                    data = q.get()
                    recording.append(data.tobytes())
                    elapsed = time.time() - start_time

                    is_silence = self.detect_silence(
                        recording, self.is_silence_threshold,
                        self.min_silence_len, self.sample_rate
                    )
                    silence_count = silence_count + 1 if is_silence else 0

                    if silence_count >= self.required_silence_times or elapsed > self.max_seconds:
                        if self.is_effective_audio(recording):
                            end_time_ts = time.time()
                            wav_path = f"{self.save_dir}/record_{current_file_idx}.wav"
                            self.save_wav(recording, self.sample_rate, wav_path)
                            abs_path = os.path.abspath(wav_path)
                            duration = end_time_ts - start_time

                            segment_info = {
                                "wav_path": abs_path,
                                "start_time": datetime.fromtimestamp(start_time).isoformat(),
                                "end_time": datetime.fromtimestamp(end_time_ts).isoformat(),
                                "duration_sec": round(duration, 2),
                            }
                            logger.info(f"录音已保存: {abs_path} ({duration:.1f}s)")
                            output_queue.put(segment_info)
                            current_file_idx += 1
                        else:
                            logger.debug(f"{datetime.now().strftime('%H:%M:%S')} 本段音频为静音，已丢弃")

                        recording = []
                        start_time = None
                        silence_count = 0

        except KeyboardInterrupt:
            logger.info("退出麦克风监听")
            output_queue.put(None)  # 发送终止信号
