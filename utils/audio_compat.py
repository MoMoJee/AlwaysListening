"""
torchaudio 兼容补丁
torchaudio >= 2.9 默认使用 torchcodec（需要 FFmpeg 系统库），
在 Windows 上不方便安装时，用 soundfile 替代音频加载。

用法: 在任何使用 torchaudio.load 的代码之前 import 本模块
    import utils.audio_compat  # noqa: F401 — 自动 patch
"""

import torchaudio
import torch
import soundfile as sf
import numpy as np
from typing import Optional, Tuple, Union, BinaryIO
import os


def _soundfile_load(
    uri: Union[BinaryIO, str, os.PathLike],
    frame_offset: int = 0,
    num_frames: int = -1,
    normalize: bool = True,
    channels_first: bool = True,
    format: Optional[str] = None,
    buffer_size: int = 4096,
    backend: Optional[str] = None,
) -> Tuple[torch.Tensor, int]:
    """使用 soundfile 替代 torchcodec 加载音频"""
    data, sample_rate = sf.read(uri, dtype="float32")

    # 处理 frame_offset 和 num_frames
    if frame_offset > 0:
        data = data[frame_offset:]
    if num_frames > 0:
        data = data[:num_frames]

    # 转为 tensor
    if data.ndim == 1:
        tensor = torch.from_numpy(data).unsqueeze(0)  # (1, samples)
    else:
        tensor = torch.from_numpy(data).T  # (channels, samples)

    if not normalize:
        tensor = (tensor * 32768.0).to(torch.int16).float()

    if not channels_first:
        tensor = tensor.T

    return tensor, sample_rate


# 检测是否需要 patch
_need_patch = False
try:
    # 尝试原始 load 是否能正常工作
    torchaudio._original_load_check = getattr(torchaudio, '_original_load_check', False)
    if not torchaudio._original_load_check:
        from torchcodec.decoders import AudioDecoder  # noqa: F401
        torchaudio._original_load_check = True
except (ImportError, RuntimeError, OSError):
    _need_patch = True

if _need_patch:
    torchaudio._original_load = torchaudio.load
    torchaudio.load = _soundfile_load
    # 标记已 patch
    torchaudio._patched_by_audio_compat = True
    import logging
    logging.getLogger("VoiceIntentSystem").info(
        "torchaudio.load 已 patch 为 soundfile 后端"
    )
