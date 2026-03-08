"""
AI 行为推荐模块 - Phase 5
根据状态机输出和意图分析，决定 AI 是否应介入
参考: SPEC Section 4.7 决策矩阵
"""

import json
import requests
from typing import Optional, List, Dict
from multiprocessing import Queue
from datetime import datetime

from storage.models import AIActionType, IntentType
from utils.logger import logger


class AIActionRecommender:
    """
    AI 行为推荐
    - 根据意图分析和对话状态，决定 AI 行为: respond / keep_listening / ignore
    - 触发 Webhook 回调
    """

    def __init__(self, config: dict, database, ai_assistants: list):
        """
        Args:
            config: ConfigLoader.settings
            database: Database 实例
            ai_assistants: AI 助手配置列表
        """
        self._db = database
        self._config = config
        self._assistants = {a["ai_id"]: a for a in ai_assistants}
        self._webhook_timeout = config.get("api", {}).get("webhook_timeout", 10)

    # ============ 主入口 ============

    def evaluate(self, state_result: dict) -> List[dict]:
        """
        评估 AI 行为推荐

        Args:
            state_result: StateMachine.process() 的输出
                {segment_info, intent, group_id, speaker_state, ai_call, timestamp}

        Returns:
            AI 行为推荐列表 [{ai_id, action, target_users, reason, confidence, ...}]
        """
        intent = state_result.get("intent", {})
        ai_call = state_result.get("ai_call", [])
        segment_info = state_result.get("segment_info", {})
        group_id = state_result.get("group_id")
        timestamp = state_result.get("timestamp", "")

        intent_type = intent.get("intent_type", "ambient")
        target_users = intent.get("target_users", [])
        speaker_id = segment_info.get("speaker_id", "unknown")
        segment_id = segment_info.get("segment_id")

        actions = []

        for ai_id, assistant in self._assistants.items():
            action_info = self._decide_action(
                ai_id=ai_id,
                assistant=assistant,
                ai_call=ai_call,
                intent_type=intent_type,
                target_users=target_users,
                speaker_id=speaker_id,
                segment_id=segment_id,
                group_id=group_id,
            )
            actions.append(action_info)

            # 持久化到数据库
            self._db.insert_ai_action(
                ai_id=action_info["ai_id"],
                action=action_info["action"],
                target_users=action_info["target_users"],
                reason=action_info["reason"],
                confidence=action_info["confidence"],
                trigger_segment_id=action_info.get("trigger_segment_id"),
            )

            # 如果推荐 respond，触发 Webhook
            if action_info["action"] == AIActionType.RESPOND.value:
                self._trigger_webhook(
                    ai_id=ai_id,
                    assistant=assistant,
                    state_result=state_result,
                    action_info=action_info,
                )

        return actions

    # ============ 决策矩阵 ============

    def _decide_action(
        self, ai_id: str, assistant: dict,
        ai_call: list, intent_type: str,
        target_users: list, speaker_id: str,
        segment_id: str, group_id: str,
    ) -> dict:
        """
        SPEC 4.7 决策矩阵:
        | 触发条件                          | 推荐行为        |
        |----------------------------------|----------------|
        | 明确@AI + 疑问句                  | respond        |
        | 隐式提问（"AI你怎么看"类）         | respond        |
        | 上下文暗示（主题与AI专长相关）      | keep_listening |
        | 纯人际对话，无AI参与               | ignore         |
        """
        # 条件1: 明确被召唤
        if ai_id in ai_call:
            # 疑问句 → respond (高置信)
            if intent_type in (IntentType.QUESTION.value, IntentType.COMMAND.value):
                return {
                    "ai_id": ai_id,
                    "action": AIActionType.RESPOND.value,
                    "target_users": [speaker_id],
                    "reason": f"用户 {speaker_id} 明确召唤 + {intent_type}",
                    "confidence": 0.95,
                    "trigger_segment_id": segment_id,
                }
            # 非疑问句但明确召唤 → respond (中置信)
            return {
                "ai_id": ai_id,
                "action": AIActionType.RESPOND.value,
                "target_users": [speaker_id],
                "reason": f"用户 {speaker_id} 明确召唤 (intent={intent_type})",
                "confidence": 0.80,
                "trigger_segment_id": segment_id,
            }

        # 条件2: 上下文话题与 AI 专长相关
        contextual_topics = []
        for rule in assistant.get("wake_rules", []):
            if rule.get("type") == "contextual":
                contextual_topics.extend(rule.get("topics", []))

        if contextual_topics and self._topic_matches(
            target_users, intent_type, contextual_topics
        ):
            return {
                "ai_id": ai_id,
                "action": AIActionType.KEEP_LISTENING.value,
                "target_users": target_users,
                "reason": "对话话题与 AI 专长相关",
                "confidence": 0.50,
                "trigger_segment_id": segment_id,
            }

        # 条件3: 纯人际对话 → ignore
        return {
            "ai_id": ai_id,
            "action": AIActionType.IGNORE.value,
            "target_users": [],
            "reason": "纯人际对话，无 AI 参与需求",
            "confidence": 0.70,
            "trigger_segment_id": segment_id,
        }

    @staticmethod
    def _topic_matches(
        target_users: list, intent_type: str, topics: list
    ) -> bool:
        """简单话题匹配（预留扩展点，当前依赖 intent_type）"""
        # 如果意图是 question/command 且没有明确 target，可能间接与 AI 相关
        if intent_type in (IntentType.QUESTION.value, IntentType.COMMAND.value):
            if not target_users:
                return True
        return False

    # ============ Webhook 回调 ============

    def _trigger_webhook(
        self, ai_id: str, assistant: dict,
        state_result: dict, action_info: dict
    ):
        """
        SPEC 5.3: 当 AI 需要响应时，POST 到配置的回调地址

        Body: {
            "ai_id": str,
            "trigger_segment": segment_info,
            "target_users": [str],
            "dialogue_context": [...],
            "recommended_response": null,
            "timestamp": str
        }
        """
        callback_url = assistant.get("callback_url")
        if not callback_url:
            logger.debug(f"AI {ai_id} 未配置 callback_url，跳过 Webhook")
            return

        segment_info = state_result.get("segment_info", {})
        group_id = state_result.get("group_id")

        # 获取对话上下文（优先用对话组内容，回退到全局最近片段）
        dialogue_context = []
        if group_id:
            group_segments = self._db.get_segments_by_group(group_id, limit=50)
            if group_segments:
                for seg in group_segments:
                    dialogue_context.append({
                        "speaker_id": seg.get("speaker_id"),
                        "transcript": seg.get("transcript"),
                        "start_time": seg.get("start_time"),
                    })
            else:
                # 对话组刚创建，回退到最近片段
                for seg in self._db.get_recent_segments(limit=10):
                    dialogue_context.append({
                        "speaker_id": seg.get("speaker_id"),
                        "transcript": seg.get("transcript"),
                        "start_time": seg.get("start_time"),
                    })
        else:
            for seg in self._db.get_recent_segments(limit=10):
                dialogue_context.append({
                    "speaker_id": seg.get("speaker_id"),
                    "transcript": seg.get("transcript"),
                    "start_time": seg.get("start_time"),
                })

        # 构建上下文查询 URL
        api_host = self._config.get("api", {}).get("host", "0.0.0.0")
        api_port = self._config.get("api", {}).get("port", 8000)
        context_url = f"http://{api_host}:{api_port}/api/v1/dialogues/{group_id}/context" if group_id else None

        payload = {
            "ai_id": ai_id,
            "group_id": group_id,
            "trigger_segment": segment_info,
            "target_users": action_info.get("target_users", []),
            "dialogue_context": dialogue_context,
            "context_api_url": context_url,
            "recommended_response": None,
            "timestamp": state_result.get("timestamp", ""),
        }

        try:
            resp = requests.post(
                callback_url,
                json=payload,
                timeout=self._webhook_timeout,
            )
            logger.info(
                f"Webhook 回调: {ai_id} → {callback_url} "
                f"status={resp.status_code}"
            )
        except requests.RequestException as e:
            logger.warning(f"Webhook 回调失败: {ai_id} → {callback_url} | {e}")

    # ============ 进程工作循环 ============

    def worker_loop(self, input_queue: Queue, output_queue: Queue = None):
        """
        工作循环: 消费状态机输出，产出 AI 行为推荐

        input_queue 中的数据格式 (来自 StateMachine):
            {"segment_info": dict, "intent": dict, "group_id": str,
             "speaker_state": str, "ai_call": list, "timestamp": str}
            或 None (终止信号)

        output_queue 中输出 (可选，供 WebSocket 推送等):
            {"state_result": dict, "ai_actions": [dict]}
            或 None (终止信号)
        """
        logger.info("AIActionRecommender 启动")

        while True:
            data = input_queue.get()
            if data is None:
                logger.info("AIActionRecommender 收到终止信号")
                if output_queue:
                    output_queue.put(None)
                break

            try:
                actions = self.evaluate(data)
                respond_actions = [
                    a for a in actions
                    if a["action"] == AIActionType.RESPOND.value
                ]
                if respond_actions:
                    logger.info(
                        f"AI 行为推荐: {len(respond_actions)} 个 respond "
                        f"({', '.join(a['ai_id'] for a in respond_actions)})"
                    )

                if output_queue:
                    output_queue.put({
                        "state_result": data,
                        "ai_actions": actions,
                    })
            except Exception as e:
                logger.error(f"AI 行为推荐异常: {e}")
