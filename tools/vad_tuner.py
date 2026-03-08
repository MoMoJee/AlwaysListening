"""
VAD 参数自动调优脚本
交互式分析当前环境噪声和语音特征，推荐最佳 VAD 参数。

工作流:
  1. 录制环境背景噪声（5秒），计算基准能量
  2. 提示用户说话，录制语音样本
  3. 分析语音/静音能量分布，计算最佳阈值
  4. 显示推荐参数 vs 当前参数
  5. 可选自动写入 settings.yaml

使用:
  python tools/vad_tuner.py [--duration 5] [--write]
"""

import argparse
import os
import sys
import time

import numpy as np
import sounddevice as sd

# 确保项目根目录在 sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

try:
    import yaml
except ImportError:
    print("请安装 PyYAML: pip install pyyaml")
    sys.exit(1)

from scipy.signal import butter, lfilter

# ============ 配置 ============
SAMPLE_RATE = 16000
CHANNELS = 1
DTYPE = "int16"
SETTINGS_PATH = os.path.join(PROJECT_ROOT, "config", "settings.yaml")


def record_audio(duration: float, prompt: str) -> np.ndarray:
    """录制音频片段"""
    print(f"\n🎤 {prompt}")
    print(f"   录制 {duration} 秒...")

    # 倒计时
    for i in range(3, 0, -1):
        print(f"   {i}...", end="\r")
        time.sleep(1)
    print(f"   ● 开始录制          ")

    audio = sd.rec(
        int(duration * SAMPLE_RATE),
        samplerate=SAMPLE_RATE,
        channels=CHANNELS,
        dtype=DTYPE,
    )
    sd.wait()
    print(f"   ✓ 录制完成 ({duration}秒)")
    return audio.flatten()


def apply_bandpass(audio: np.ndarray, lowcut: int = 250, highcut: int = 3400) -> np.ndarray:
    """带通滤波"""
    nyq = 0.5 * SAMPLE_RATE
    low = lowcut / nyq
    high = highcut / nyq
    b, a = butter(4, [low, high], btype="band")
    return lfilter(b, a, audio.astype(np.float64))


def analyze_energy(audio: np.ndarray, chunk_size: int = 1024) -> dict:
    """分析音频能量分布"""
    abs_audio = np.abs(audio.astype(np.float64))

    # 分块能量
    n_chunks = len(abs_audio) // chunk_size
    if n_chunks == 0:
        return {"mean": 0, "std": 0, "p10": 0, "p50": 0, "p90": 0, "max": 0, "chunk_energies": []}

    chunk_energies = []
    for i in range(n_chunks):
        chunk = abs_audio[i * chunk_size : (i + 1) * chunk_size]
        chunk_energies.append(np.mean(chunk))

    chunk_energies = np.array(chunk_energies)
    return {
        "mean": float(np.mean(chunk_energies)),
        "std": float(np.std(chunk_energies)),
        "p10": float(np.percentile(chunk_energies, 10)),
        "p50": float(np.percentile(chunk_energies, 50)),
        "p90": float(np.percentile(chunk_energies, 90)),
        "max": float(np.max(chunk_energies)),
        "chunk_energies": chunk_energies,
    }


def compute_silence_threshold(noise_stats: dict, speech_stats: dict) -> int:
    """计算静音阈值: 在噪声最大值和语音最小值之间取中间点"""
    noise_upper = noise_stats["p90"]
    speech_lower = speech_stats["p10"]
    # 偏向噪声侧，避免把安静语音误判为静音
    threshold = noise_upper + (speech_lower - noise_upper) * 0.6
    return max(int(threshold), 50)


def compute_energy_threshold(noise_filtered_stats: dict, speech_filtered_stats: dict) -> int:
    """计算最小音频能量阈值（带通滤波后）"""
    noise_mean = noise_filtered_stats["mean"]
    speech_mean = speech_filtered_stats["mean"]
    # 在噪声和语音之间取偏向噪声的阈值
    threshold = noise_mean + (speech_mean - noise_mean) * 0.3
    return max(int(threshold), 10)


def compute_silence_times(noise_stats: dict, chunk_size: int = 1024) -> int:
    """估算所需的连续静音块数"""
    # 基于 0.4s 静音窗口和 chunk_size 的关系
    chunks_per_400ms = int(0.4 * SAMPLE_RATE / chunk_size)
    # 推荐值: 静音窗口时间约 1.2~1.5 秒的 chunk 数
    # required_silence_times 表示连续多少个 chunk 阈值内算静音
    return max(15, chunks_per_400ms * 3)


def load_current_settings() -> dict:
    """加载当前 settings.yaml"""
    if not os.path.exists(SETTINGS_PATH):
        return {}
    with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def save_settings(settings: dict):
    """保存到 settings.yaml"""
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        yaml.dump(settings, f, default_flow_style=False, allow_unicode=True, sort_keys=False)


def format_comparison(param_name: str, current, recommended, unit: str = "") -> str:
    """格式化对比显示"""
    arrow = "→"
    if current == recommended:
        status = "✓ 无变化"
    elif isinstance(current, (int, float)) and isinstance(recommended, (int, float)):
        diff = recommended - current
        pct = (diff / current * 100) if current else 0
        status = f"{'↑' if diff > 0 else '↓'} {abs(diff):.0f} ({pct:+.0f}%)"
    else:
        status = "已更新"

    return f"  {param_name:30s}  {str(current):>8s} {arrow} {str(recommended):>8s} {unit:>4s}  {status}"


def main():
    parser = argparse.ArgumentParser(description="VAD 参数自动调优")
    parser.add_argument("--duration", type=float, default=5, help="每段录制时长(秒)")
    parser.add_argument("--write", action="store_true", help="自动写入 settings.yaml")
    args = parser.parse_args()

    print("=" * 60)
    print("  VAD 参数自动调优工具")
    print("  基于当前环境噪声和语音特征推荐最佳参数")
    print("=" * 60)

    # 显示当前参数
    settings = load_current_settings()
    current_vad = settings.get("vad", {})
    print("\n📋 当前 VAD 参数:")
    print(f"  is_silence_threshold:      {current_vad.get('is_silence_threshold', '未设置')}")
    print(f"  audio_min_energy_threshold: {current_vad.get('audio_min_energy_threshold', '未设置')}")
    print(f"  required_silence_times:     {current_vad.get('required_silence_times', '未设置')}")
    print(f"  min_silence_len:           {current_vad.get('min_silence_len', '未设置')}")
    print(f"  bandpass:                  {current_vad.get('bandpass_lowcut', 250)}-{current_vad.get('bandpass_highcut', 3400)} Hz")

    # 列出音频设备
    print(f"\n🔊 默认输入设备: {sd.query_devices(kind='input')['name']}")

    # Step 1: 录制环境噪声
    noise_audio = record_audio(args.duration, "请保持安静，录制环境背景噪声")
    noise_stats = analyze_energy(noise_audio)
    noise_filtered = apply_bandpass(noise_audio)
    noise_filtered_stats = analyze_energy(noise_filtered)

    print(f"\n📊 噪声分析:")
    print(f"  原始能量 - 均值: {noise_stats['mean']:.1f}, P90: {noise_stats['p90']:.1f}, 最大: {noise_stats['max']:.1f}")
    print(f"  滤波能量 - 均值: {noise_filtered_stats['mean']:.1f}, P90: {noise_filtered_stats['p90']:.1f}")

    # Step 2: 录制语音样本
    speech_audio = record_audio(args.duration, "请正常说话（比如念一段话）")
    speech_stats = analyze_energy(speech_audio)
    speech_filtered = apply_bandpass(speech_audio)
    speech_filtered_stats = analyze_energy(speech_filtered)

    print(f"\n📊 语音分析:")
    print(f"  原始能量 - 均值: {speech_stats['mean']:.1f}, P10: {speech_stats['p10']:.1f}, P90: {speech_stats['p90']:.1f}")
    print(f"  滤波能量 - 均值: {speech_filtered_stats['mean']:.1f}, P10: {speech_filtered_stats['p10']:.1f}")

    # 信噪比
    snr = speech_stats["mean"] / max(noise_stats["mean"], 1)
    print(f"\n📈 信噪比 (SNR): {snr:.1f}x")
    if snr < 2:
        print("  ⚠ 信噪比偏低，建议降低环境噪声或靠近麦克风")
    elif snr > 10:
        print("  ✓ 信噪比良好")

    # Step 3: 计算推荐参数
    rec_silence_threshold = compute_silence_threshold(noise_stats, speech_stats)
    rec_energy_threshold = compute_energy_threshold(noise_filtered_stats, speech_filtered_stats)
    rec_silence_times = compute_silence_times(noise_stats)

    # 保持其他参数不变
    rec_min_silence_len = current_vad.get("min_silence_len", 0.4)
    rec_bandpass_lowcut = current_vad.get("bandpass_lowcut", 250)
    rec_bandpass_highcut = current_vad.get("bandpass_highcut", 3400)

    print("\n" + "=" * 60)
    print("  推荐参数对比")
    print("=" * 60)
    print(f"  {'参数':30s}  {'当前':>8s}   {'推荐':>8s}")
    print(f"  {'-'*30}  {'-'*8}   {'-'*8}")
    print(format_comparison(
        "is_silence_threshold",
        current_vad.get("is_silence_threshold", "N/A"),
        rec_silence_threshold
    ))
    print(format_comparison(
        "audio_min_energy_threshold",
        current_vad.get("audio_min_energy_threshold", "N/A"),
        rec_energy_threshold
    ))
    print(format_comparison(
        "required_silence_times",
        current_vad.get("required_silence_times", "N/A"),
        rec_silence_times
    ))
    print(format_comparison(
        "min_silence_len",
        current_vad.get("min_silence_len", "N/A"),
        rec_min_silence_len,
        "sec"
    ))

    # Step 4: 写入或提示
    if args.write:
        write = True
    else:
        print(f"\n是否将推荐参数写入 {SETTINGS_PATH}?")
        answer = input("输入 y 确认，其他键跳过: ").strip().lower()
        write = answer == "y"

    if write:
        settings.setdefault("vad", {})
        settings["vad"]["is_silence_threshold"] = rec_silence_threshold
        settings["vad"]["audio_min_energy_threshold"] = rec_energy_threshold
        settings["vad"]["required_silence_times"] = rec_silence_times
        settings["vad"]["min_silence_len"] = rec_min_silence_len
        settings["vad"]["bandpass_enabled"] = current_vad.get("bandpass_enabled", True)
        settings["vad"]["bandpass_lowcut"] = rec_bandpass_lowcut
        settings["vad"]["bandpass_highcut"] = rec_bandpass_highcut
        save_settings(settings)
        print(f"\n✓ 已写入 {SETTINGS_PATH}")
        print("  重启 VoiceIntentSystem 后生效")
    else:
        print("\n取消写入。你可以手动修改 config/settings.yaml 中的 vad 配置。")

    print()


if __name__ == "__main__":
    main()
