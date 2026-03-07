"""
意图识别引擎 - Phase 4
消费经去重清洗后的语音片段，通过 LLM 分析意图
参考: SPEC Section 4.5 LLM Prompt 结构
参考: MOMOJEE/listener.py 的 detect_is_calling() 唤醒词匹配降级逻辑
"""

import json
import re
from typing import Optional, List, Dict
from multiprocessing import Queue

from storage.models import IntentResult, IntentType
from utils.logger import logger


class IntentEngine:
    """
    意图识别引擎
    - LLM 模式: 通过 LLM Prompt 分析意图（主路径）
    - 规则引擎: LLM 不可用时使用唤醒词匹配降级
    """

    # LLM System Prompt
    SYSTEM_PROMPT = (
        "你是对话意图分析助手。你的任务是分析一段实时语音转写文本的意图。\n"
        "请严格按照要求输出 JSON，不要输出任何额外文字。\n\n"
        "## AI 召唤判定规则（ai_call 字段）\n"
        "按优先级从高到低判断是否需要触发 AI 响应：\n"
        "1. **显式召唤**：说话人直接称呼 AI 名字（如\"小助手帮我查一下\"）→ 必须触发\n"
        "2. **上下文隐式召唤**：虽没直呼名字，但结合上下文和对话组成员，说话人的意图显然是在向 AI 提问/下指令。判断依据包括:\n"
        "   - 对话组中只有该说话人和 AI，没有其他人类参与者 → 发言大概率是对 AI 说的\n"
        "   - 上一轮 AI 刚回答过，说话人紧接着追问/继续话题 → 属于多轮对话延续\n"
        "   - 说话人明确说\"你\"并搭配请求（如\"你帮我看看\"\"你说呢\"），且上下文中最近交互对象是 AI\n"
        "3. **不触发**：说话人明显在和**其他人类**对话（有其他参与者且对话方向明确），或者纯闲聊/自言自语\n\n"
        "## intent_type 判断依据\n"
        "- question: 包含疑问词或语调为疑问\n"
        "- command: 明确指令（打开、关闭、设置、搜索、帮我）\n"
        "- greeting: 问候语（你好、早上好、嗨）\n"
        "- statement: 陈述事实或表达观点\n"
        "- ambient: 无意义语音、背景噪音、语气词、片段不完整\n"
    )

    # User Prompt 模板
    USER_PROMPT_TEMPLATE = """\
## 当前信息
- 说话人: {speaker_name}
- 当前说话: "{transcript}"

## AI 助手列表
{ai_assistants_text}

## 对话组上下文
{group_context}

## 注册用户
{registered_users}

## 输出格式
请以纯JSON格式输出（不要 markdown 代码块）：
{{
  "target_users": [],
  "intent_type": "question 或 statement 或 greeting 或 command 或 ambient",
  "dialogue_effect": {{
    "group_id": "new 或 join 或 leave 或 update 或 none"
  }},
  "ai_call": [],
  "ai_call_confidence": "high 或 medium 或 none",
  "reasoning": "简短判断理由"
}}

注意：
- target_users: 这句话是对谁说的，填入实际用户名，没有明确对象则为空数组
- ai_call: 如果判断说话人意图是对 AI 说的（显式或隐式），填入 ai_id；否则为空数组 []
- ai_call_confidence: high=显式称呼了AI名字, medium=根据上下文推断是对AI说的, none=不是对AI说的
- dialogue_effect 的值说明: new=开启新对话, update=延续当前对话, none=不影响对话
"""

    def __init__(self, config: dict, llm_client, database, ai_assistants: list):
        """
        Args:
            config: ConfigLoader.settings
            llm_client: LLMClient 实例
            database: Database 实例
            ai_assistants: AI 助手配置列表
        """
        intent_cfg = config.get("intent", {})
        self.model_key = intent_cfg.get("default_model", "qwen3-1.7b-local")
        self.context_in_group = intent_cfg.get("context_in_group", 5)
        self.context_out_group = intent_cfg.get("context_out_group", 1)

        self._llm = llm_client
        self._db = database
        self._ai_assistants = ai_assistants

        # 预编译唤醒词规则（用于降级模式）
        self._wake_rules = self._build_wake_rules(ai_assistants)

        # 调试: 保存最近一次 LLM 调用的完整信息
        self._last_debug = None

    # ============ 主入口 ============

    def analyze(self, segment_info: dict) -> Optional[IntentResult]:
        """
        分析一条语音片段的意图

        Args:
            segment_info: 包含 transcript, speaker_id, start_time 等字段的 dict

        Returns:
            IntentResult 或 None（无法分析时）
        """
        transcript = segment_info.get("transcript", "")
        speaker_id = segment_info.get("speaker_id")
        speaker_name = speaker_id or "unknown"

        # 1. 尝试 LLM 分析
        result = self._analyze_with_llm(transcript, speaker_name)

        # 2. LLM 失败时降级到规则引擎
        if result is None:
            logger.warning("LLM 意图分析失败，降级到规则引擎")
            result = self._analyze_with_rules(transcript, speaker_name)
            self._last_debug = {
                "messages": [{"role": "system", "content": "规则引擎降级（LLM 不可用）"}],
                "response": result.reasoning if result else "规则引擎也无结果",
                "model_key": "rule_engine_fallback",
            }

        if result:
            logger.info(
                f"意图分析: type={result.intent_type.value}, "
                f"ai_call={result.ai_call}, target={result.target_users}"
            )

        return result

    # ============ LLM 模式 ============

    def _analyze_with_llm(self, transcript: str, speaker_name: str) -> Optional[IntentResult]:
        """通过 LLM 分析意图"""
        # 构建上下文
        group_context = self._build_group_context(speaker_name)
        registered_users = self._build_registered_users_text()

        ai_assistants_text = self._build_ai_assistants_text()

        user_prompt = self.USER_PROMPT_TEMPLATE.format(
            speaker_name=speaker_name,
            transcript=transcript,
            group_context=group_context,
            registered_users=registered_users,
            ai_assistants_text=ai_assistants_text,
        )

        messages = [
            {"role": "system", "content": self.SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        text = self._llm.call_text(
            messages,
            model_key=self.model_key,
            scene="intent_recognition",
        )

        # 保存调试信息
        self._last_debug = {
            "messages": messages,
            "response": text or "",
            "model_key": self.model_key,
        }

        if not text:
            return None

        return self._parse_llm_response(text)

    def _parse_llm_response(self, text: str) -> Optional[IntentResult]:
        """解析 LLM 返回的 JSON"""
        try:
            # 尝试从文本中提取 JSON 块
            json_match = re.search(r'\{[\s\S]*\}', text)
            if not json_match:
                logger.warning(f"LLM 返回中未找到 JSON: {text[:100]}")
                return None

            data = json.loads(json_match.group())

            # 映射 intent_type
            intent_str = data.get("intent_type", "ambient").lower()
            try:
                intent_type = IntentType(intent_str)
            except ValueError:
                intent_type = IntentType.AMBIENT

            return IntentResult(
                target_users=data.get("target_users", []),
                intent_type=intent_type,
                dialogue_effect=data.get("dialogue_effect", {}),
                ai_call=data.get("ai_call", []),
                reasoning=data.get("reasoning", ""),
            )
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.warning(f"LLM 意图 JSON 解析失败: {e} | text={text[:100]}")
            return None

    # ============ 上下文构建 ============

    def _build_group_context(self, speaker_name: str) -> str:
        """构建对话组上下文文本（组内最近 N 条 + 组外最近 M 条 + 参与者角色信息）"""
        lines = []

        # 获取 AI 助手名字集合（用于区分人类和AI参与者）
        ai_names = set()
        for a in self._ai_assistants:
            ai_names.add(a.get("name", ""))
            ai_names.add(a.get("ai_id", ""))

        # 获取活跃对话组
        active_groups = self._db.get_active_dialogue_groups()

        if not active_groups:
            lines.append("（暂无活跃对话组）")
            # 补充最近几条全局记录作为上下文
            recent = self._db.get_recent_segments(limit=self.context_out_group)
            for seg in recent:
                spk = seg.get("speaker_id", "unknown")
                txt = seg.get("transcript", "")
                t = seg.get("start_time", "")
                lines.append(f"  [{t}] {spk}: {txt}")
            return "\n".join(lines)

        # 组内上下文
        for group in active_groups[:3]:  # 最多展示3个活跃组
            gid = group.get("group_id", "")
            participants = group.get("participants", "[]")
            if isinstance(participants, str):
                try:
                    participants = json.loads(participants)
                except (json.JSONDecodeError, TypeError):
                    participants = []

            # 标注参与者角色
            annotated = []
            human_count = 0
            ai_count = 0
            for p in participants:
                if p in ai_names:
                    annotated.append(f"{p}[AI]")
                    ai_count += 1
                else:
                    annotated.append(f"{p}[人]")
                    human_count += 1

            lines.append(f"### 对话组 {gid} (参与者: {', '.join(annotated)}, 人类{human_count}人 AI{ai_count}个)")

            # 组内最近 N 条
            recent = self._db.get_recent_segments(limit=self.context_in_group)
            for seg in recent:
                spk = seg.get("speaker_id", "unknown")
                txt = seg.get("transcript", "")
                t = seg.get("start_time", "")
                lines.append(f"  [{t}] {spk}: {txt}")

        # 组外最近 1 条
        out_recent = self._db.get_recent_segments(limit=self.context_out_group)
        if out_recent:
            lines.append("\n### 其他上下文")
            for seg in out_recent:
                spk = seg.get("speaker_id", "unknown")
                txt = seg.get("transcript", "")
                t = seg.get("start_time", "")
                lines.append(f"  [{t}] {spk}: {txt}")

        return "\n".join(lines)

    def _build_registered_users_text(self) -> str:
        """构建注册用户列表文本"""
        users = self._db.get_all_users()
        if not users:
            return "（暂无注册用户）"
        return ", ".join(
            f"{u['name']}({u['user_id']})" for u in users
        )

    def _build_ai_assistants_text(self) -> str:
        """构建 AI 助手列表文本，供 LLM 知道哪些名字是 AI"""
        if not self._ai_assistants:
            return "（暂无 AI 助手）"
        lines = []
        for a in self._ai_assistants:
            ai_id = a.get("ai_id", "")
            name = a.get("name", "")
            patterns = []
            topics = []
            for rule in a.get("wake_rules", []):
                if rule.get("type") == "explicit":
                    patterns.extend(rule.get("patterns", []))
                elif rule.get("type") == "contextual":
                    topics.extend(rule.get("topics", []))
            desc = f"- {name}(id={ai_id}), 显式唤醒词: {', '.join(patterns)}"
            if topics:
                desc += f", 擅长话题: {', '.join(topics)}"
            lines.append(desc)
        return "\n".join(lines)

    # ============ 规则引擎降级 ============

    def _build_wake_rules(self, ai_assistants: list) -> Dict[str, dict]:
        """预编译唤醒词规则，供规则引擎使用"""
        rules = {}
        for assistant in ai_assistants:
            ai_id = assistant.get("ai_id", "")
            wake = assistant.get("wake_rules", [])
            prefix_list = assistant.get("awaking_words_prefix", [])

            explicit_patterns = []
            implicit_keywords = []
            for rule in wake:
                rtype = rule.get("type", "")
                if rtype == "explicit":
                    explicit_patterns.extend(rule.get("patterns", []))
                elif rtype == "implicit":
                    implicit_keywords.extend(rule.get("keywords", []))

            rules[ai_id] = {
                "explicit": [p.lower() for p in explicit_patterns],
                "implicit": [k.lower() for k in implicit_keywords],
                "prefix": [p.lower() for p in prefix_list],
            }
        return rules

    def _analyze_with_rules(self, transcript: str, speaker_name: str) -> IntentResult:
        """
        规则引擎降级：基于唤醒词匹配 + 简单上下文线索判断意图
        """
        text_lower = transcript.lower().strip()
        ai_calls = []
        confidence = "none"

        for ai_id, rules in self._wake_rules.items():
            # 显式唤醒：文本中包含 AI 名称/代号
            for pattern in rules["explicit"]:
                if pattern in text_lower:
                    ai_calls.append(ai_id)
                    confidence = "high"
                    break
            else:
                # 前缀唤醒：以问候语开头 + AI名称
                for prefix in rules["prefix"]:
                    if text_lower.startswith(prefix):
                        for ep in rules["explicit"]:
                            if ep in text_lower:
                                ai_calls.append(ai_id)
                                confidence = "high"
                                break
                        break

        # 推断意图类型
        intent_type = self._infer_intent_type_by_rules(text_lower)

        reasoning = "规则引擎降级判定"
        if ai_calls:
            reasoning += f"，显式匹配AI: {ai_calls}"

        return IntentResult(
            target_users=[],
            intent_type=intent_type,
            dialogue_effect={},
            ai_call=ai_calls,
            reasoning=reasoning,
        )

    @staticmethod
    def _infer_intent_type_by_rules(text: str) -> IntentType:
        """基于简单规则推断意图类型"""
        # 问句
        if text.endswith("?") or text.endswith("？") or any(
            kw in text for kw in ["吗", "呢", "什么", "怎么", "为什么", "哪", "谁", "几"]
        ):
            return IntentType.QUESTION

        # 命令
        if any(kw in text for kw in ["帮我", "请", "打开", "关闭", "搜索", "查一下"]):
            return IntentType.COMMAND

        # 问候
        if any(kw in text for kw in ["你好", "早上好", "晚上好", "下午好", "hello", "hi", "嘿"]):
            return IntentType.GREETING

        # 默认: 陈述
        return IntentType.STATEMENT

    # ============ 进程工作循环 ============

    def worker_loop(self, input_queue: Queue, output_queue: Queue):
        """
        独立进程中运行的工作循环
        消费去重清洗后的 segment_info，产出带意图分析的结果

        input_queue 中的数据格式:
            {"wav_path": str, "transcript": str, "speaker_id": str, ...}
            或 None (终止信号)

        output_queue 中输出:
            {"segment_info": dict, "intent": IntentResult.model_dump()}
            或 None (终止信号)
        """
        logger.info(f"IntentEngine 启动, model={self.model_key}")

        while True:
            segment_info = input_queue.get()
            if segment_info is None:
                logger.info("IntentEngine 收到终止信号")
                output_queue.put(None)
                break

            try:
                result = self.analyze(segment_info)
                if result:
                    output_queue.put({
                        "segment_info": segment_info,
                        "intent": result.model_dump(),
                    })
            except Exception as e:
                logger.error(f"意图分析异常: {e}")
