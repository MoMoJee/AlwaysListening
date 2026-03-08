"""
去重与清洗模块 - Phase 4
负责过滤重复语音片段和无效文本
参考: MOMOJEE/listener.py 的 _fallback_validity_check()
参考: SPEC Section 4.4
"""

import re
from typing import Optional, List

from utils.logger import logger


class DedupCleaner:
    """
    去重与清洗
    - 去重: 5秒时间窗 + 同说话人 + 文本相似度>80% (Levenshtein)
    - 清洗: 纯语气词/太短/纯数字符号 → 无效
    """

    # 常见语气词/填充词（用于清洗判断）
    FILLER_WORDS = {
        "嗯", "啊", "呃", "哦", "噢", "哈", "嘿", "唉",
        "这个", "那个", "然后", "就是", "就是说", "所以说",
        "对对对", "好好好", "嗯嗯", "啊啊", "哎",
    }

    # 标点/符号正则（用于清洗后判断纯符号）
    _PUNCT_RE = re.compile(
        r'^[\s\u3000\.\,\!\?\;\:\'\"\(\)\[\]\{\}\<\>\-\_\=\+\/'
        r'\\\|\@\#\$\%\^\&\*\~\`'
        r'\u3001\u3002\uff01\uff1f\uff0c\uff1b\uff1a\u2026\u2014'
        r'\u300a\u300b\u201c\u201d\u2018\u2019\uff08\uff09\u3010\u3011]+$'
    )

    def __init__(self, config: dict):
        """
        Args:
            config: ConfigLoader.settings，包含 dedup section
        """
        dedup_cfg = config.get("dedup", {})
        self.time_window_sec = dedup_cfg.get("time_window_sec", 5)
        self.text_similarity_threshold = dedup_cfg.get("text_similarity_threshold", 0.8)
        self.min_text_length = dedup_cfg.get("min_text_length", 2)

    # ============ 清洗 ============

    def is_valid_text(self, text: str) -> bool:
        """
        判断文本是否有效（通过清洗规则后）

        无效条件:
          1. 空白或 None
          2. 纯语气词
          3. 太短 (< min_text_length 字)
          4. 纯数字
          5. 纯标点/符号
        """
        if not text or not text.strip():
            return False

        cleaned = text.strip()

        # 去除语气词后检查
        remaining = self._remove_fillers(cleaned)
        if not remaining:
            logger.debug(f"清洗: 纯语气词 → '{cleaned}'")
            return False

        # 长度检查（去除标点后的中文/字母字符数）
        content_chars = re.sub(r'[\s\W]', '', remaining)
        if len(content_chars) < self.min_text_length:
            logger.debug(f"清洗: 太短({len(content_chars)}字) → '{cleaned}'")
            return False

        # 纯数字
        if re.match(r'^\d+$', content_chars):
            logger.debug(f"清洗: 纯数字 → '{cleaned}'")
            return False

        # 纯符号/标点
        if self._PUNCT_RE.match(cleaned):
            logger.debug(f"清洗: 纯符号 → '{cleaned}'")
            return False

        return True

    def _remove_fillers(self, text: str) -> str:
        """移除语气词/填充词，返回剩余文本"""
        remaining = text
        for filler in sorted(self.FILLER_WORDS, key=len, reverse=True):
            remaining = remaining.replace(filler, "")
        # 去除残留标点和空白
        remaining = re.sub(r'[\s\u3000，。、！？；：…—,.!?;:\-]+', '', remaining)
        return remaining.strip()

    # ============ 去重 ============

    def is_duplicate(self, text: str, speaker_id: Optional[str],
                     start_time: str, recent_segments: List[dict]) -> bool:
        """
        判断是否为重复片段

        条件（三者同时满足）:
          1. 时间窗口内（5秒）
          2. 同一说话人
          3. 文本相似度 > 80%

        Args:
            text: 当前片段文本
            speaker_id: 当前说话人 ID
            start_time: 当前片段开始时间（ISO 格式）
            recent_segments: 最近的语音片段列表（从数据库查得）
        """
        if not text or not recent_segments:
            return False

        from datetime import datetime

        try:
            current_time = datetime.fromisoformat(start_time)
        except (ValueError, TypeError):
            return False

        for seg in recent_segments:
            seg_text = seg.get("transcript", "")
            seg_speaker = seg.get("speaker_id")
            seg_time_str = seg.get("start_time", "")

            if not seg_text:
                continue

            # 条件1: 历史片段必须有已识别的说话人
            # unknown/未识别的历史记录不参与去重——避免「unknown说了X，随后注册用户说X」被误判为重复
            if not seg_speaker or seg_speaker in ("unknown_speaker", "unknown", ""):
                continue

            # 同一说话人检查：当前说话人已识别时，必须与历史说话人相同才判重
            if speaker_id and speaker_id != seg_speaker:
                continue

            # 条件2: 时间窗口
            try:
                seg_time = datetime.fromisoformat(seg_time_str)
                time_diff = abs((current_time - seg_time).total_seconds())
                if time_diff > self.time_window_sec:
                    continue
            except (ValueError, TypeError):
                continue

            # 条件3: 文本相似度
            similarity = self._levenshtein_similarity(text, seg_text)
            if similarity > self.text_similarity_threshold:
                logger.debug(
                    f"去重: '{text[:30]}' 与 '{seg_text[:30]}' "
                    f"相似度 {similarity:.2f} > {self.text_similarity_threshold}"
                )
                return True

        return False

    @staticmethod
    def _levenshtein_similarity(s1: str, s2: str) -> float:
        """计算两个字符串的 Levenshtein 相似度 (0~1)"""
        if s1 == s2:
            return 1.0
        len1, len2 = len(s1), len(s2)
        if len1 == 0 or len2 == 0:
            return 0.0

        # 空间优化的 Levenshtein 距离（仅保留两行）
        prev = list(range(len2 + 1))
        curr = [0] * (len2 + 1)

        for i in range(1, len1 + 1):
            curr[0] = i
            for j in range(1, len2 + 1):
                cost = 0 if s1[i - 1] == s2[j - 1] else 1
                curr[j] = min(
                    prev[j] + 1,      # 删除
                    curr[j - 1] + 1,   # 插入
                    prev[j - 1] + cost  # 替换
                )
            prev, curr = curr, prev

        distance = prev[len2]
        max_len = max(len1, len2)
        return 1.0 - distance / max_len
