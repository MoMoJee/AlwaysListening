"""
意图识别引擎 - Phase 4
消费经去重清洗后的语音片段，通过 LLM 分析意图
参考: SPEC Section 4.5 LLM Prompt 结构
参考: MOMOJEE/listener.py 的 detect_is_calling() 唤醒词匹配降级逻辑
"""

import json
import os
import re
from datetime import datetime, timedelta
from typing import Optional, List, Dict
from multiprocessing import Queue

from storage.models import IntentResult, IntentType
from utils.logger import logger


class IntentEngine:
    """
    意图识别引擎
    - LLM 模式: 通过 LLM Prompt 分析意图（主路径）
    - 规则引擎: LLM 不可用时使用唤醒词匹配降级
    - 热重载: 每次 analyze() 时检测 ai_assistants.yaml 变更并自动重载
    """

    # LLM System Prompt
    SYSTEM_PROMPT = (
        "你是对话意图分析助手。分析实时语音转写文本的意图，判断是否需要AI介入。\n"
        "请严格按照要求输出 JSON，不要输出任何额外文字。\n\n"
        "## AI 召唤判定规则（ai_call / ai_call_confidence 字段）\n\n"
        "### 显式召唤 → ai_call_confidence = \"explicit\"\n"
        "说话人直呼了 AI 名字或唤醒词（如\"笨笨虾帮我查一下\"）→ 必须触发。\n\n"
        "### 隐式召唤 → ai_call_confidence = \"contextual\"\n"
        "没有直呼名字，但以下任一情况成立时仍应在 ai_call 中填入对应 AI：\n\n"
        "**关键词触发类:**\n"
        "- 含\"问问AI\"、\"问下AI\"、\"让AI来\"、\"AI能不能\"、\"AI怎么看\"、\"AI说说\"、\"交给AI\"、\"叫AI\"等表达\n"
        "- 提到\"测试AI\"、\"试试AI\"、\"体验AI功能\"、\"看看AI能不能\"、\"问问AI意见\"\n\n"
        "**上下文推断类:**\n"
        "- 对话组中只有该说话人和AI（无其他人类）→ 任何问题/请求几乎一定是对AI说的\n"
        "- AI在上一轮刚有发言，说话人紧接着追问或延续同一话题（多轮对话延续）\n"
        "- 说话人用\"你\"发出请求（\"你帮我\"\"你来说说\"），且上下文最近交互对象是AI\n"
        "- 说话人发出无明确接收者的悬空问题，且满足以下任一条件:\n"
        "  (a) 对话组中只有该说话人和AI（无其他人类），或\n"
        "  (b) 该话题之前已有AI回应、尚无人类回答，说话人继续追问\n"
        "  注意：多人对话中的悬空问题通常是抛给在场人类的，不应默认触发AI\n\n"
        "**能力匹配类:**\n"
        "- 话题内容落入AI的能力范围（在下方各AI的 capabilities 中列出），且说话人语气是在寻求帮助/解答/操作\n"
        "  注意：仅话题相关不够，还需要有\"寻求帮助\"的语境（问句、请求、\n"
        "  \"有没有\"\"能不能\"\"怎么做\"\"帮我\"等），纯闲聊不触发\n\n"
        "### 不触发 → ai_call_confidence = \"none\"\n"
        "AI 是补充手段而非默认回应者，以下情况即使话题涉及 AI 能力范围，也应判定为 none：\n\n"
        "**人类之间的明确对话（最高优先级）:**\n"
        "- 说话人明确对某具体人类说话（直呼名字，或 \"你\" 且上下文中另一人类刚刚发言/回复）\n"
        "- 对话组中有 ≥2 名人类，且话题的问答在人类之间正在流畅进行（有来有往）\n"
        "- 上下文显示某人类刚给出了相关回答，当前说话是跟进、确认或追问\n\n"
        "**话题相关但无真实 AI 需求:**\n"
        "- 说话人在\"讨论 AI 这个话题\"，而非向 AI 发出具体请求\n"
        "  （\"AI 现在好强\"、\"公司在考虑用 AI\"、\"你觉得 AI 靠谱吗\" 等——后者是对人类发问）\n"
        "- 反问句、修辞疑问，语气是感慨/确认而非真实求解\n"
        "  （\"这不简单吗\"、\"有谁不知道这个\"、\"这也太扯了吧\"）\n"
        "- 情绪抒发、吐槽、感慨，不含具体信息需求或操作请求\n"
        "- 说话人在讲故事、描述经历，说话目的是陈述而非求助\n\n"
        "**上下文表明话题已闭合或无需 AI:**\n"
        "- 上下文中该话题已被人类解决或给出明确结论，当前是确认/收尾\n"
        "  （\"哦这样啊\"、\"好知道了\"、\"嗯有道理\"）\n"
        "- 说话人正在等待某人类的回复（该人刚被提到或刚结束发言，轮到他接话）\n\n"
        "**AI 介入会打扰的社交场景:**\n"
        "- 话题涉及人际关系、情感倾诉、个人经历，AI 参与会显得突兀\n"
        "- 多人对话中的打趣、玩笑、闲聊等纯社交互动\n\n"
        "**从上下文节奏/规律推断:**\n"
        "- 观察对话组历史：若该类型问题一直被某人类回答，AI 无需抢答\n"
        "- 快速来回节奏（A问B答 A问B答）表明对话属于人类之间，AI 不应介入\n"
        "- 悬空问题（无明确接收者）在多人对话中通常是抛给在场人类的，\n"
        "  只有当对话组中仅有说话人和 AI、或该话题之前只有 AI 回应过时，才考虑触发\n\n"
        "## AI 静默模式\n"
        "下方 \"AI 静默状态\" 中列出当前处于静默的 AI。对于静默状态的 AI：\n"
        "- 仅当 ai_call_confidence = \"explicit\"（直呀其名）时才可以触发\n"
        "- 所有隐式/contextual 场景均不触发，即使正常情况下应该响应\n"
        "- 若说话人直呀 AI 名字并表示 \"AI可以说话了\"/\"静默结束\"/\"恢复正常\" 等，\n"
        "  则在 ai_silence_update 中填 { \"ai_id\": \"xxx\", \"action\": \"resume\" }\n"
        "- 若说话人明确要求某 AI 不要说话/先别插嘴/山静久矣 等，\n"
        "  则在 ai_silence_update 中填 { \"ai_id\": \"xxx\", \"action\": \"silence\" }\n"
        "  静默指令必须是明确点名 AI，广泛的 \"AI 都别说\" 也触发静默\n\n"
        "## intent_type 判断依据\n"
        "- question: 含疑问词或语调为疑问\n"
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
  "intent_type": "question|statement|greeting|command|ambient",
  "dialogue_effect": {{
    "group_id": "new|join|update|none"
  }},
  "ai_call": [],
  "ai_call_confidence": "explicit|contextual|none",
  "reasoning": "简短判断理由（30字内）"
}}

注意：
- target_users: 这句话对谁说的，只能填注册用户列表中存在的用户名，无明确对象则为 []
- ai_call: 若判定需要AI响应（显式或隐式），填入 ai_id；否则为 []
- ai_call_confidence: explicit=直呼了AI名字, contextual=根据上下文推断是对AI说的, none=不是对AI
- 判定原则: 先问"人类能否处理这个"，若能则 none；只有明确需要AI介入时才填 contextual/explicit
"""

    def __init__(self, config: dict, llm_client, database, config_loader=None, ai_assistants: list = None):
        """
        Args:
            config: ConfigLoader.settings (dict)
            llm_client: LLMClient 实例
            database: Database 实例
            config_loader: ConfigLoader 实例（用于热重载 ai_assistants.yaml）
            ai_assistants: 直接传入 AI 助手列表（config_loader 为 None 时使用）
        """
        intent_cfg = config.get("intent", {})
        self.model_key = intent_cfg.get("default_model", "qwen3-1.7b-local")
        self.context_in_group = intent_cfg.get("context_in_group", 5)
        self.context_out_group = intent_cfg.get("context_out_group", 1)
        self.context_max_hours = intent_cfg.get("context_max_hours", 1)
        self.context_max_count = intent_cfg.get("context_max_count", 200)
        self.ai_silence_timeout_min = intent_cfg.get("ai_silence_timeout_min", 60)

        self._llm = llm_client
        self._db = database
        self._config_loader = config_loader

        # AI 静默状态跟踪：{ai_id: silenced_since datetime or None}
        self._ai_silenced: Dict[str, datetime] = {}

        # 热重载支持：记录 ai_assistants.yaml 的修改时间
        self._ai_assistants_yaml_path = None
        self._ai_assistants_mtime = 0.0
        if config_loader is not None:
            self._ai_assistants_yaml_path = config_loader.config_dir / "ai_assistants.yaml"
            self._ai_assistants = config_loader.get_ai_assistants()
            try:
                self._ai_assistants_mtime = self._ai_assistants_yaml_path.stat().st_mtime
            except OSError:
                pass
        else:
            self._ai_assistants = ai_assistants or []

        # 热重载支持：记录 users.yaml 的修改时间
        self._users_yaml_path = None
        self._users_mtime = 0.0
        self._users_config = []
        if config_loader is not None:
            self._users_yaml_path = config_loader.config_dir / "users.yaml"
            self._users_config = config_loader.get_registered_users_config()
            try:
                self._users_mtime = self._users_yaml_path.stat().st_mtime
            except OSError:
                pass

        # 预编译唤醒词规则（用于降级模式）
        self._wake_rules = self._build_wake_rules(self._ai_assistants)

        # 调试: 保存最近一次 LLM 调用的完整信息
        self._last_debug = None

    def _reload_ai_assistants_if_changed(self):
        """检测 ai_assistants.yaml 是否有变动，有则热重载"""
        if self._config_loader is None or self._ai_assistants_yaml_path is None:
            return
        try:
            mtime = self._ai_assistants_yaml_path.stat().st_mtime
            if mtime != self._ai_assistants_mtime:
                self._config_loader.reload_ai_assistants()
                self._ai_assistants = self._config_loader.get_ai_assistants()
                self._wake_rules = self._build_wake_rules(self._ai_assistants)
                self._ai_assistants_mtime = mtime
                logger.info("ai_assistants.yaml 已热重载")
        except Exception as e:
            logger.warning(f"热重载 ai_assistants 失败: {e}")

    def _reload_users_if_changed(self):
        """检测 users.yaml 是否有变动，有则热重载"""
        if self._config_loader is None or self._users_yaml_path is None:
            return
        try:
            mtime = self._users_yaml_path.stat().st_mtime
            if mtime != self._users_mtime:
                self._config_loader.reload_registered_users()
                self._users_config = self._config_loader.get_registered_users_config()
                self._users_mtime = mtime
                logger.info("users.yaml 已热重载")
        except Exception as e:
            logger.warning(f"热重载 users 失败: {e}")

    # ============ 主入口 ============

    def analyze(self, segment_info: dict) -> Optional[IntentResult]:
        """
        分析一条语音片段的意图

        Args:
            segment_info: 包含 transcript, speaker_id, start_time 等字段的 dict

        Returns:
            IntentResult 或 None（无法分析时）
        """
        # 热重载：每次分析前检查 ai_assistants.yaml 和 users.yaml 是否更新
        self._reload_ai_assistants_if_changed()
        self._reload_users_if_changed()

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
            # 3. 处理 AI 静默状态更新（来自 LLM 检测到的明确指令）
            self._apply_silence_update(result)

            # 4. 静默模式强制执行：已静默的 AI 只接受 explicit
            if result.ai_call and result.ai_call_confidence != "explicit":
                filtered = [ai_id for ai_id in result.ai_call if not self._is_ai_silenced(ai_id)]
                if filtered != result.ai_call:
                    logger.info(
                        f"静默模式过滤: {result.ai_call} → {filtered} "
                        f"(confidence={result.ai_call_confidence})"
                    )
                    result.ai_call = filtered
                    if not filtered:
                        result.ai_call_confidence = "none"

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
        ai_silence_status = self._build_silence_status_text()

        user_prompt = self.USER_PROMPT_TEMPLATE.format(
            speaker_name=speaker_name,
            transcript=transcript,
            group_context=group_context,
            registered_users=registered_users,
            ai_assistants_text=ai_assistants_text,
            ai_silence_status=ai_silence_status,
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

            # 归一化 ai_call_confidence（兼容旧格式 high/medium/none）
            confidence_raw = data.get("ai_call_confidence", "none").lower()
            if confidence_raw in ("high", "explicit"):
                confidence = "explicit"
            elif confidence_raw in ("medium", "contextual"):
                confidence = "contextual"
            else:
                confidence = "none"

            return IntentResult(
                target_users=data.get("target_users", []),
                intent_type=intent_type,
                dialogue_effect=data.get("dialogue_effect", {}),
                ai_call=data.get("ai_call", []),
                ai_call_confidence=confidence,
                reasoning=data.get("reasoning", ""),
                ai_silence_update=data.get("ai_silence_update") or None,
            )
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.warning(f"LLM 意图 JSON 解析失败: {e} | text={text[:100]}")
            return None

    # ============ AI 静默模式 ============

    def _is_ai_silenced(self, ai_id: str) -> bool:
        """判断某 AI 当前是否处于静默模式（含超时自动恢复）"""
        since = self._ai_silenced.get(ai_id)
        if since is None:
            return False
        if self.ai_silence_timeout_min > 0:
            elapsed_min = (datetime.now() - since).total_seconds() / 60
            if elapsed_min > self.ai_silence_timeout_min:
                del self._ai_silenced[ai_id]
                logger.info(f"AI {ai_id} 静默超时自动恢复（已静默 {elapsed_min:.0f} 分钟）")
                return False
        return True

    def _apply_silence_update(self, result: IntentResult):
        """根据 LLM 检测到的明确静默/恢复指令更新静默状态"""
        update = result.ai_silence_update
        if not update or not isinstance(update, dict):
            return
        ai_id = update.get("ai_id", "")
        action = update.get("action", "")
        if not ai_id:
            return
        if action == "silence":
            self._ai_silenced[ai_id] = datetime.now()
            logger.info(f"AI {ai_id} 进入静默模式（用户明确要求）")
        elif action == "resume":
            if ai_id in self._ai_silenced:
                del self._ai_silenced[ai_id]
                logger.info(f"AI {ai_id} 静默已解除（用户明确恢复）")

    def _build_silence_status_text(self) -> str:
        """构建 AI 静默状态文本，注入 Prompt"""
        active_silences = []
        for ai_id, since in list(self._ai_silenced.items()):
            if not self._is_ai_silenced(ai_id):
                continue  # 已超时自动恢复的跳过
            ai_name = next(
                (a.get("name", ai_id) for a in self._ai_assistants if a.get("ai_id") == ai_id),
                ai_id,
            )
            elapsed_min = int((datetime.now() - since).total_seconds() / 60)
            active_silences.append(
                f"- {ai_name} (id={ai_id}) 处于静默模式，已静默 {elapsed_min} 分钟；"
                f"只响应直呼其名的显式召唤，隐式触发全部屏蔽"
            )
        if not active_silences:
            return "（当前无 AI 处于静默模式，所有 AI 正常响应）"
        timeout_hint = (
            f"（静默将在约 {self.ai_silence_timeout_min} 分钟后自动解除，"
            f"或等待用户直呼 AI 名字并明确说可以继续说话）"
            if self.ai_silence_timeout_min > 0
            else "（静默将持续直到用户显式解除）"
        )
        return "\n".join(active_silences) + "\n" + timeout_hint

    # ============ 上下文构建 ============

    @staticmethod
    def _fmt_time(iso_str: str) -> str:
        """将 ISO 时间戳格式化为可读短格式: 今天显示 HH:MM:SS，非今天显示 MM-DD HH:MM"""
        try:
            dt = datetime.fromisoformat(iso_str)
            now = datetime.now()
            if dt.date() == now.date():
                return dt.strftime("%H:%M:%S")
            return dt.strftime("%m-%d %H:%M")
        except (ValueError, TypeError):
            return iso_str or "?"

    def _build_group_context(self, speaker_name: str) -> str:
        """构建对话组上下文文本（带时间戳格式化、时间窗口过滤、条数上限）"""
        lines = []
        remaining = self.context_max_count
        from_time = (datetime.now() - timedelta(hours=self.context_max_hours)).isoformat()

        # 获取 AI 助手名字集合（用于区分人类和AI参与者）
        ai_names = set()
        for a in self._ai_assistants:
            ai_names.add(a.get("name", ""))
            ai_names.add(a.get("ai_id", ""))

        # 获取活跃对话组
        active_groups = self._db.get_active_dialogue_groups()

        if not active_groups:
            lines.append("（暂无活跃对话组）")
            limit = min(self.context_out_group, remaining)
            recent = self._db.get_recent_segments(limit=limit, from_time=from_time)
            for seg in recent:
                spk = seg.get("speaker_id", "unknown")
                txt = seg.get("transcript", "")
                t = self._fmt_time(seg.get("start_time", ""))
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

            # 组内最近 N 条（受时间窗口和总量上限约束）
            limit = min(self.context_in_group, remaining)
            recent = self._db.get_recent_segments(limit=limit, from_time=from_time)
            for seg in recent:
                spk = seg.get("speaker_id", "unknown")
                txt = seg.get("transcript", "")
                t = self._fmt_time(seg.get("start_time", ""))
                lines.append(f"  [{t}] {spk}: {txt}")
            remaining -= len(recent)
            if remaining <= 0:
                return "\n".join(lines)

        # 组外最近条目
        limit = min(self.context_out_group, remaining)
        out_recent = self._db.get_recent_segments(limit=limit, from_time=from_time)
        if out_recent:
            lines.append("\n### 其他上下文")
            for seg in out_recent:
                spk = seg.get("speaker_id", "unknown")
                txt = seg.get("transcript", "")
                t = self._fmt_time(seg.get("start_time", ""))
                lines.append(f"  [{t}] {spk}: {txt}")

        return "\n".join(lines)

    def _build_registered_users_text(self) -> str:
        """构建注册用户列表文本（含 ASR patterns 和用户描述，用于意图判断提示）"""
        users = self._db.get_all_users()
        if not users:
            return "（暂无注册用户）\ntarget_users 只能为空数组 []"

        # 建立 YAML 配置索引
        users_config_map = {u["user_id"]: u for u in self._users_config}

        names = [u['name'] for u in users]
        lines = []
        has_patterns = False
        for u in users:
            uid = u['user_id']
            name = u['name']
            cfg = users_config_map.get(uid, {})
            patterns = cfg.get("patterns", [])
            description = cfg.get("description", "")

            entry = f"- {name} (user_id={uid})"
            if patterns:
                entry += f"，ASR别名: {', '.join(patterns)}"
                has_patterns = True
            if description:
                entry += f"，描述: {description}"
            lines.append(entry)

        lines.append(f"（target_users 只能从以上用户名中选择: {names}，或为空数组 []）")
        if has_patterns:
            lines.append(
                "（注意: 当对话中出现用户的 ASR别名时，极可能是在对该用户说话，"
                "应将其纳入 target_users 判断）"
            )
        return "\n".join(lines)

    def _build_ai_assistants_text(self) -> str:
        """构建 AI 助手列表文本，包含能力描述和隐式触发规则"""
        if not self._ai_assistants:
            return "（暂无 AI 助手）"
        lines = []
        for a in self._ai_assistants:
            ai_id = a.get("ai_id", "")
            name = a.get("name", "")
            persona = a.get("persona", "")
            capabilities = a.get("capabilities", [])
            implicit_rules = a.get("implicit_trigger_rules", [])

            # 显式唤醒词
            explicit_patterns = []
            for rule in a.get("wake_rules", []):
                if rule.get("type") == "explicit":
                    explicit_patterns.extend(rule.get("patterns", []))

            lines.append(f"### {name} (id={ai_id})")
            if persona:
                lines.append(f"  人设: {persona}")
            if explicit_patterns:
                lines.append(f"  显式唤醒词: {', '.join(explicit_patterns)}")
            if capabilities:
                lines.append("  能力范围（话题涉及以下能力且在寻求帮助时应触发）:")
                for cap in capabilities:
                    lines.append(f"    · {cap}")
            if implicit_rules:
                lines.append("  隐式触发规则（满足任意一条即触发，无需直呼名字）:")
                for rule in implicit_rules:
                    lines.append(f"    · {rule}")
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
