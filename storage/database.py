"""
SQLite 数据库操作模块
对应 VoiceIntentSystem-SPEC Section 3 的所有数据模型表
"""

import sqlite3
import json
import time
import os
from pathlib import Path
from typing import Optional, List
from contextlib import contextmanager

from utils.logger import logger


class Database:
    """SQLite 数据库管理"""

    def __init__(self, db_path: str = None):
        if db_path is None:
            db_path = "data/voice_intent.sqlite3"
        self.db_path = db_path
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self):
        """初始化所有表"""
        with self._conn() as conn:
            c = conn.cursor()

            # 注册用户表
            c.execute('''
                CREATE TABLE IF NOT EXISTS registered_users (
                    user_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    type TEXT NOT NULL DEFAULT 'human',
                    voiceprint_enrolled INTEGER DEFAULT 0,
                    voiceprint_features TEXT,
                    ai_config TEXT,
                    created_at TEXT NOT NULL
                )
            ''')

            # 语音片段表
            c.execute('''
                CREATE TABLE IF NOT EXISTS audio_segments (
                    segment_id TEXT PRIMARY KEY,
                    source_mic TEXT DEFAULT 'mic_001',
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    duration_sec REAL NOT NULL,
                    audio_path TEXT NOT NULL,
                    transcript TEXT,
                    speaker_id TEXT,
                    confidence REAL,
                    is_duplicate INTEGER DEFAULT 0,
                    group_id TEXT,
                    created_at TEXT NOT NULL
                )
            ''')

            # 兼容已有数据库：为旧表添加 group_id 列
            try:
                c.execute("ALTER TABLE audio_segments ADD COLUMN group_id TEXT")
            except sqlite3.OperationalError:
                pass  # 列已存在

            # 对话组表
            c.execute('''
                CREATE TABLE IF NOT EXISTS dialogue_groups (
                    group_id TEXT PRIMARY KEY,
                    participants TEXT DEFAULT '[]',
                    status TEXT DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    last_active_at TEXT NOT NULL,
                    ended_at TEXT
                )
            ''')

            # 用户状态表
            c.execute('''
                CREATE TABLE IF NOT EXISTS user_states (
                    user_id TEXT PRIMARY KEY,
                    state TEXT DEFAULT 'inactive',
                    dialogue_groups TEXT DEFAULT '[]',
                    last_spoke_at TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES registered_users(user_id)
                )
            ''')

            # AI 行为推荐表
            c.execute('''
                CREATE TABLE IF NOT EXISTS ai_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ai_id TEXT NOT NULL,
                    action TEXT NOT NULL DEFAULT 'ignore',
                    target_users TEXT DEFAULT '[]',
                    reason TEXT DEFAULT '',
                    suggested_response TEXT,
                    confidence REAL DEFAULT 0.0,
                    trigger_segment_id TEXT,
                    created_at TEXT NOT NULL
                )
            ''')

        logger.info("数据库初始化完成")

    # ============ 注册用户 ============

    def insert_user(self, user_id: str, name: str, user_type: str = "human",
                    ai_config: dict = None) -> bool:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                '''INSERT OR REPLACE INTO registered_users
                   (user_id, name, type, voiceprint_enrolled, ai_config, created_at)
                   VALUES (?, ?, ?, 0, ?, ?)''',
                (user_id, name, user_type,
                 json.dumps(ai_config) if ai_config else None,
                 self._now())
            )
        return True

    def get_user(self, user_id: str) -> Optional[dict]:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM registered_users WHERE user_id = ?", (user_id,))
            row = c.fetchone()
            return dict(row) if row else None

    def get_all_users(self) -> List[dict]:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM registered_users")
            return [dict(row) for row in c.fetchall()]

    def update_user_voiceprint(self, user_id: str, features: list) -> bool:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                '''UPDATE registered_users
                   SET voiceprint_enrolled = 1, voiceprint_features = ?
                   WHERE user_id = ?''',
                (json.dumps(features), user_id)
            )
        return True

    # ============ 语音片段 ============

    def insert_segment(self, segment_id: str, start_time: str, end_time: str,
                       duration_sec: float, audio_path: str,
                       source_mic: str = "mic_001",
                       transcript: str = None, speaker_id: str = None,
                       confidence: float = None) -> bool:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                '''INSERT INTO audio_segments
                   (segment_id, source_mic, start_time, end_time, duration_sec,
                    audio_path, transcript, speaker_id, confidence, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (segment_id, source_mic, start_time, end_time, duration_sec,
                 audio_path, transcript, speaker_id, confidence, self._now())
            )
        return True

    def update_segment(self, segment_id: str, **kwargs) -> bool:
        if not kwargs:
            return False
        set_parts = []
        values = []
        for k, v in kwargs.items():
            set_parts.append(f"{k} = ?")
            values.append(v)
        values.append(segment_id)
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                f"UPDATE audio_segments SET {', '.join(set_parts)} WHERE segment_id = ?",
                values
            )
        return True

    def get_segment(self, segment_id: str) -> Optional[dict]:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM audio_segments WHERE segment_id = ?", (segment_id,))
            row = c.fetchone()
            return dict(row) if row else None

    def get_recent_segments(self, limit: int = 50, user_id: str = None,
                            from_time: str = None, to_time: str = None) -> List[dict]:
        query = "SELECT * FROM audio_segments WHERE 1=1"
        params = []
        if user_id:
            query += " AND speaker_id = ?"
            params.append(user_id)
        if from_time:
            query += " AND start_time >= ?"
            params.append(from_time)
        if to_time:
            query += " AND end_time <= ?"
            params.append(to_time)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(query, params)
            return [dict(row) for row in c.fetchall()]

    # ============ 对话组 ============

    def insert_dialogue_group(self, group_id: str, participants: list) -> bool:
        now = self._now()
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                '''INSERT INTO dialogue_groups
                   (group_id, participants, status, created_at, last_active_at)
                   VALUES (?, ?, 'active', ?, ?)''',
                (group_id, json.dumps(participants), now, now)
            )
        return True

    def update_dialogue_group(self, group_id: str, **kwargs) -> bool:
        if not kwargs:
            return False
        set_parts = []
        values = []
        for k, v in kwargs.items():
            set_parts.append(f"{k} = ?")
            if k == "participants" and isinstance(v, list):
                values.append(json.dumps(v))
            else:
                values.append(v)
        values.append(group_id)
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                f"UPDATE dialogue_groups SET {', '.join(set_parts)} WHERE group_id = ?",
                values
            )
        return True

    def get_active_dialogue_groups(self) -> List[dict]:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM dialogue_groups WHERE status = 'active' ORDER BY last_active_at DESC")
            return [dict(row) for row in c.fetchall()]

    def get_dialogue_group(self, group_id: str) -> Optional[dict]:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM dialogue_groups WHERE group_id = ?", (group_id,))
            row = c.fetchone()
            return dict(row) if row else None

    def get_segments_by_group(self, group_id: str, limit: int = 100) -> List[dict]:
        """获取指定对话组的语音片段（按时间正序）"""
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                "SELECT * FROM audio_segments WHERE group_id = ? ORDER BY start_time ASC LIMIT ?",
                (group_id, limit)
            )
            return [dict(row) for row in c.fetchall()]

    # ============ 用户状态 ============

    def upsert_user_state(self, user_id: str, state: str,
                          dialogue_groups: list = None,
                          last_spoke_at: str = None) -> bool:
        now = self._now()
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                '''INSERT INTO user_states (user_id, state, dialogue_groups, last_spoke_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                       state = excluded.state,
                       dialogue_groups = excluded.dialogue_groups,
                       last_spoke_at = excluded.last_spoke_at,
                       updated_at = excluded.updated_at''',
                (user_id, state,
                 json.dumps(dialogue_groups or []),
                 last_spoke_at, now)
            )
        return True

    def get_user_state(self, user_id: str) -> Optional[dict]:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM user_states WHERE user_id = ?", (user_id,))
            row = c.fetchone()
            return dict(row) if row else None

    def get_all_user_states(self) -> List[dict]:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM user_states")
            return [dict(row) for row in c.fetchall()]

    # ============ AI 行为推荐 ============

    def insert_ai_action(self, ai_id: str, action: str,
                         target_users: list, reason: str,
                         confidence: float,
                         trigger_segment_id: str = None,
                         suggested_response: str = None) -> bool:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute(
                '''INSERT INTO ai_actions
                   (ai_id, action, target_users, reason, suggested_response,
                    confidence, trigger_segment_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (ai_id, action, json.dumps(target_users), reason,
                 suggested_response, confidence, trigger_segment_id, self._now())
            )
        return True

    def get_recent_ai_actions(self, limit: int = 10) -> List[dict]:
        with self._conn() as conn:
            c = conn.cursor()
            c.execute("SELECT * FROM ai_actions ORDER BY created_at DESC LIMIT ?", (limit,))
            return [dict(row) for row in c.fetchall()]

    # ============ 工具方法 ============

    @staticmethod
    def _now() -> str:
        from datetime import datetime
        return datetime.now().isoformat()
