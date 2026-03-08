"""
状态机引擎 - Phase 5
消费 intent_queue，管理对话组和用户状态
参考: SPEC Section 4.6 状态定义与转移规则
参考: MOMOJEE/CallDetector.py 的状态机模式
"""

import json
import time
import uuid
import threading
from typing import Optional, List, Dict
from multiprocessing import Queue
from datetime import datetime

from storage.models import (
    UserState, DialogueStatus, IntentResult, IntentType,
    AIActionType,
)
from utils.logger import logger


class StateMachine:
    """
    状态机引擎
    - 管理用户状态: speaking / listening / silent / inactive
    - 管理对话组状态: active / paused / ended
    - 超时检测: 沉默10s / 组暂停120s / 组结束600s
    """

    def __init__(self, config: dict, database):
        """
        Args:
            config: ConfigLoader.settings
            database: Database 实例
        """
        sm_cfg = config.get("state_machine", {})
        self.silence_timeout_sec = sm_cfg.get("silence_timeout_sec", 10)
        self.group_pause_timeout_sec = sm_cfg.get("group_pause_timeout_sec", 120)
        self.group_end_timeout_sec = sm_cfg.get("group_end_timeout_sec", 600)

        self._db = database

        # 内存中缓存活跃状态（减少 DB 查询）
        self._user_states: Dict[str, dict] = {}
        # {user_id: {"state": str, "dialogue_groups": [str], "last_spoke_at": str}}

        self._groups: Dict[str, dict] = {}
        # {group_id: {"participants": [str], "status": str, "last_active_at": str}}

        # 超时检查线程
        self._running = False
        self._timeout_thread: Optional[threading.Thread] = None

        # 载入数据库中已有的活跃状态
        self._load_active_state()

    # ============ 初始化 ============

    def _load_active_state(self):
        """从数据库加载当前活跃对话组和用户状态"""
        active_groups = self._db.get_active_dialogue_groups()
        for g in active_groups:
            gid = g["group_id"]
            participants = g.get("participants", "[]")
            if isinstance(participants, str):
                try:
                    participants = json.loads(participants)
                except (json.JSONDecodeError, TypeError):
                    participants = []
            self._groups[gid] = {
                "participants": participants,
                "status": g.get("status", "active"),
                "last_active_at": g.get("last_active_at", ""),
            }

        all_states = self._db.get_all_user_states()
        for s in all_states:
            uid = s["user_id"]
            dg = s.get("dialogue_groups", "[]")
            if isinstance(dg, str):
                try:
                    dg = json.loads(dg)
                except (json.JSONDecodeError, TypeError):
                    dg = []
            self._user_states[uid] = {
                "state": s.get("state", "inactive"),
                "dialogue_groups": dg,
                "last_spoke_at": s.get("last_spoke_at"),
            }

        logger.info(
            f"状态机加载完成: {len(self._groups)} 个活跃对话组, "
            f"{len(self._user_states)} 个用户状态"
        )

    # ============ 主入口 ============

    def process(self, segment_info: dict, intent: dict) -> Optional[dict]:
        """
        处理一条带意图的语音片段，更新对话组和用户状态

        Args:
            segment_info: 语音片段信息 (wav_path, transcript, speaker_id, ...)
            intent: IntentResult.model_dump() 字典

        Returns:
            处理结果 dict，包含状态变更和 AI 行为建议信息
        """
        speaker_id = segment_info.get("speaker_id")
        transcript = segment_info.get("transcript", "")
        start_time = segment_info.get("start_time", "")
        segment_id = segment_info.get("segment_id")
        now_iso = datetime.now().isoformat()

        if not speaker_id:
            speaker_id = "unknown_speaker"

        intent_type = intent.get("intent_type", "ambient")
        target_users = intent.get("target_users", [])
        dialogue_effect = intent.get("dialogue_effect", {})
        ai_call = intent.get("ai_call", [])

        logger.info(
            f"状态机处理: speaker={speaker_id}, intent={intent_type}, "
            f"effect={dialogue_effect}, ai_call={ai_call}"
        )

        # 1. 确定/创建对话组
        group_id = self._resolve_dialogue_group(
            speaker_id, target_users, dialogue_effect, now_iso
        )

        # 1.5 将对话组 ID 写入语音片段记录
        if group_id and segment_id:
            self._db.update_segment(segment_id, group_id=group_id)

        # 2. 更新说话人状态 → speaking
        self._set_user_state(speaker_id, UserState.SPEAKING, group_id, now_iso)

        # 3. 更新同组其他参与者 → listening
        if group_id and group_id in self._groups:
            for participant in self._groups[group_id]["participants"]:
                if participant != speaker_id:
                    self._set_user_state(
                        participant, UserState.LISTENING, group_id, now_iso
                    )

        # 4. 更新对话组活跃时间
        if group_id and group_id in self._groups:
            self._groups[group_id]["last_active_at"] = now_iso
            self._db.update_dialogue_group(group_id, last_active_at=now_iso)

        # 5. 构建返回结果（供 AI Action 模块消费）
        result = {
            "segment_info": segment_info,
            "intent": intent,
            "group_id": group_id,
            "speaker_state": UserState.SPEAKING.value,
            "ai_call": ai_call,
            "timestamp": now_iso,
        }

        return result

    # ============ 对话组管理 ============

    def _resolve_dialogue_group(
        self, speaker_id: str, target_users: List[str],
        dialogue_effect: dict, now_iso: str
    ) -> Optional[str]:
        """
        根据意图分析结果确定对话组

        逻辑:
        1. dialogue_effect 中有明确的 group_id → 直接使用
        2. dialogue_effect 中值为 "new" → 创建新对话组
        3. 说话人已在某活跃对话组 → 使用该组
        4. 默认 → 创建新对话组
        """
        # 解析 dialogue_effect
        # 格式: {"group_id": "new|join|leave|update|none"} 或 {"dg_xxx": "update"}
        effect_action = None
        effect_group_id = None

        for key, value in dialogue_effect.items():
            if value == "new":
                effect_action = "new"
                break
            elif value in ("join", "update"):
                effect_action = value
                effect_group_id = key
                break
            elif value == "leave":
                effect_action = "leave"
                effect_group_id = key
                break

        # 处理 "leave"
        if effect_action == "leave" and effect_group_id:
            self._remove_from_group(speaker_id, effect_group_id, now_iso)
            return None

        # 处理 "new"
        if effect_action == "new":
            participants = [speaker_id] + [
                u for u in target_users if u != speaker_id
            ]
            return self._create_dialogue_group(participants, now_iso)

        # 处理 "join" / "update" 到指定组
        if effect_group_id and effect_group_id in self._groups:
            # 确保说话人在组内
            self._add_to_group(speaker_id, effect_group_id, now_iso)
            # 也把 target_users 加入
            for u in target_users:
                if u != speaker_id:
                    self._add_to_group(u, effect_group_id, now_iso)
            return effect_group_id

        # 查找说话人已参与的活跃对话组
        existing_group = self._find_active_group_for_user(speaker_id)
        if existing_group:
            # 也将 target_users 加入该组
            for u in target_users:
                if u != speaker_id:
                    self._add_to_group(u, existing_group, now_iso)
            return existing_group

        # 默认: 创建新对话组
        participants = [speaker_id] + [
            u for u in target_users if u != speaker_id
        ]
        return self._create_dialogue_group(participants, now_iso)

    def _create_dialogue_group(self, participants: List[str], now_iso: str) -> str:
        """创建新对话组"""
        group_id = f"dg_{uuid.uuid4().hex[:8]}"
        self._groups[group_id] = {
            "participants": list(set(participants)),
            "status": "active",
            "last_active_at": now_iso,
        }
        self._db.insert_dialogue_group(group_id, list(set(participants)))
        logger.info(f"创建对话组: {group_id}, 参与者: {participants}")

        # 更新各参与者的 dialogue_groups
        for uid in participants:
            if uid not in self._user_states:
                self._user_states[uid] = {
                    "state": "inactive",
                    "dialogue_groups": [],
                    "last_spoke_at": None,
                }
            if group_id not in self._user_states[uid]["dialogue_groups"]:
                self._user_states[uid]["dialogue_groups"].append(group_id)

        return group_id

    def _add_to_group(self, user_id: str, group_id: str, now_iso: str):
        """将用户加入对话组"""
        if group_id not in self._groups:
            return

        group = self._groups[group_id]
        if user_id not in group["participants"]:
            group["participants"].append(user_id)
            self._db.update_dialogue_group(
                group_id, participants=group["participants"]
            )
            logger.info(f"用户 {user_id} 加入对话组 {group_id}")

        # 更新用户的 dialogue_groups
        if user_id not in self._user_states:
            self._user_states[user_id] = {
                "state": "inactive",
                "dialogue_groups": [],
                "last_spoke_at": None,
            }
        if group_id not in self._user_states[user_id]["dialogue_groups"]:
            self._user_states[user_id]["dialogue_groups"].append(group_id)

    def _remove_from_group(self, user_id: str, group_id: str, now_iso: str):
        """将用户从对话组移除"""
        if group_id not in self._groups:
            return

        group = self._groups[group_id]
        if user_id in group["participants"]:
            group["participants"].remove(user_id)
            self._db.update_dialogue_group(
                group_id, participants=group["participants"]
            )
            logger.info(f"用户 {user_id} 离开对话组 {group_id}")

        # 更新用户状态
        if user_id in self._user_states:
            dg = self._user_states[user_id]["dialogue_groups"]
            if group_id in dg:
                dg.remove(group_id)

            # 如果不在任何对话组 → inactive
            if not dg:
                self._set_user_state(user_id, UserState.INACTIVE, None, now_iso)

        # 如果对话组空了 → ended
        if not group["participants"]:
            self._end_group(group_id, now_iso)

    def _find_active_group_for_user(self, user_id: str) -> Optional[str]:
        """查找用户当前参与的活跃对话组（取最近活跃的）"""
        if user_id not in self._user_states:
            return None

        user_groups = self._user_states[user_id].get("dialogue_groups", [])
        best_group = None
        best_time = ""

        for gid in user_groups:
            if gid in self._groups and self._groups[gid]["status"] == "active":
                lat = self._groups[gid].get("last_active_at", "")
                if lat > best_time:
                    best_time = lat
                    best_group = gid

        return best_group

    # ============ 用户状态管理 ============

    def _set_user_state(self, user_id: str, state: UserState,
                        group_id: Optional[str], now_iso: str):
        """更新用户状态（内存 + 数据库）"""
        if user_id not in self._user_states:
            self._user_states[user_id] = {
                "state": "inactive",
                "dialogue_groups": [],
                "last_spoke_at": None,
            }

        user = self._user_states[user_id]
        old_state = user["state"]
        user["state"] = state.value

        if group_id and group_id not in user["dialogue_groups"]:
            user["dialogue_groups"].append(group_id)

        last_spoke = now_iso if state == UserState.SPEAKING else user.get("last_spoke_at")
        if state == UserState.SPEAKING:
            user["last_spoke_at"] = now_iso

        # 写入数据库
        self._db.upsert_user_state(
            user_id=user_id,
            state=state.value,
            dialogue_groups=user["dialogue_groups"],
            last_spoke_at=last_spoke,
        )

        if old_state != state.value:
            logger.debug(f"用户状态变更: {user_id} {old_state} → {state.value}")

    # ============ 超时管理 ============

    def start_timeout_checker(self):
        """启动超时检查后台线程"""
        if self._running:
            return
        self._running = True
        self._timeout_thread = threading.Thread(
            target=self._timeout_loop, daemon=True, name="StateMachine-Timeout"
        )
        self._timeout_thread.start()
        logger.info("状态机超时检查已启动")

    def stop_timeout_checker(self):
        """停止超时检查"""
        self._running = False
        if self._timeout_thread:
            self._timeout_thread.join(timeout=5)
            self._timeout_thread = None

    def _timeout_loop(self):
        """超时检查循环（后台线程）"""
        while self._running:
            try:
                self._check_timeouts()
            except Exception as e:
                logger.error(f"超时检查异常: {e}")
            time.sleep(5)  # 每 5 秒检查一次

    def _check_timeouts(self):
        """检查所有超时条件"""
        now = datetime.now()
        now_iso = now.isoformat()

        # 1. 检查用户沉默超时: speaking → silent
        for user_id, user in list(self._user_states.items()):
            if user["state"] in (UserState.SPEAKING.value, UserState.LISTENING.value):
                last_spoke = user.get("last_spoke_at")
                if last_spoke:
                    try:
                        spoke_time = datetime.fromisoformat(last_spoke)
                        idle_sec = (now - spoke_time).total_seconds()
                        if idle_sec > self.silence_timeout_sec:
                            self._set_user_state(
                                user_id, UserState.SILENT, None, now_iso
                            )
                    except (ValueError, TypeError):
                        pass

        # 2. 检查对话组超时
        for gid, group in list(self._groups.items()):
            if group["status"] != "active":
                continue

            last_active = group.get("last_active_at", "")
            if not last_active:
                continue

            try:
                active_time = datetime.fromisoformat(last_active)
                idle_sec = (now - active_time).total_seconds()
            except (ValueError, TypeError):
                continue

            # 检查是否所有参与者都沉默
            all_silent = all(
                self._user_states.get(uid, {}).get("state")
                in (UserState.SILENT.value, UserState.INACTIVE.value, None)
                for uid in group["participants"]
            )

            # 全员沉默 + 超过暂停超时 → paused
            if all_silent and idle_sec > self.group_pause_timeout_sec:
                self._pause_group(gid, now_iso)
            # 无活动超过结束超时 → ended
            elif idle_sec > self.group_end_timeout_sec:
                self._end_group(gid, now_iso)

    def _pause_group(self, group_id: str, now_iso: str):
        """暂停对话组"""
        if group_id not in self._groups:
            return

        self._groups[group_id]["status"] = "paused"
        self._db.update_dialogue_group(group_id, status="paused")
        logger.info(f"对话组暂停: {group_id}")

    def _end_group(self, group_id: str, now_iso: str):
        """结束对话组"""
        if group_id not in self._groups:
            return

        group = self._groups[group_id]
        group["status"] = "ended"
        self._db.update_dialogue_group(
            group_id, status="ended", ended_at=now_iso
        )
        logger.info(f"对话组结束: {group_id}")

        # 参与者从该组移除，无其他活跃组则 → inactive
        for uid in group["participants"]:
            if uid in self._user_states:
                dg = self._user_states[uid]["dialogue_groups"]
                if group_id in dg:
                    dg.remove(group_id)
                # 检查是否还有其他活跃组
                has_active = any(
                    self._groups.get(g, {}).get("status") == "active"
                    for g in dg
                )
                if not has_active:
                    self._set_user_state(uid, UserState.INACTIVE, None, now_iso)

        # 从缓存移除
        del self._groups[group_id]

    # ============ 状态查询 ============

    def get_all_user_states(self) -> Dict[str, dict]:
        """获取所有用户当前状态"""
        return dict(self._user_states)

    def get_active_groups(self) -> Dict[str, dict]:
        """获取所有活跃对话组"""
        return {
            gid: g for gid, g in self._groups.items()
            if g["status"] == "active"
        }

    def get_user_state(self, user_id: str) -> Optional[dict]:
        """获取指定用户状态"""
        return self._user_states.get(user_id)

    # ============ 进程工作循环 ============

    def worker_loop(self, input_queue: Queue, output_queue: Queue):
        """
        工作循环: 消费 intent_queue，产出状态变更 + AI 行为信息

        input_queue 中的数据格式 (来自 IntentEngine):
            {"segment_info": dict, "intent": IntentResult.model_dump()}
            或 None (终止信号)

        output_queue 中输出:
            {"segment_info": dict, "intent": dict, "group_id": str,
             "speaker_state": str, "ai_call": list, "timestamp": str}
            或 None (终止信号)
        """
        logger.info("StateMachine 启动")
        self.start_timeout_checker()

        try:
            while True:
                data = input_queue.get()
                if data is None:
                    logger.info("StateMachine 收到终止信号")
                    output_queue.put(None)
                    break

                try:
                    segment_info = data.get("segment_info", {})
                    intent = data.get("intent", {})
                    result = self.process(segment_info, intent)
                    if result:
                        output_queue.put(result)
                except Exception as e:
                    logger.error(f"状态机处理异常: {e}")
        finally:
            self.stop_timeout_checker()
