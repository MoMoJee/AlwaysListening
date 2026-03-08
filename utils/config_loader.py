import os
import yaml
from pathlib import Path
from typing import Any, Optional

from utils.logger import logger


class ConfigLoader:
    """配置加载器 - 从 YAML 文件加载配置，支持环境变量替换和热加载"""

    def __init__(self, config_dir: str = None):
        if config_dir:
            self.config_dir = Path(config_dir)
        else:
            self.config_dir = self._get_project_root() / "config"

        self._settings: dict = {}
        self._models: dict = {}
        self._ai_assistants: dict = {}
        self._registered_users: dict = {}
        self._load_all()

    @staticmethod
    def _get_project_root() -> Path:
        current_path = Path(os.getcwd())
        for path in [current_path] + list(current_path.parents):
            if any((path / marker).exists() for marker in
                   ['.git', 'requirements.txt', 'pyproject.toml', 'setup.py']):
                return path
        return current_path

    def _load_all(self):
        self._settings = self._load_yaml("settings.yaml")
        self._models = self._load_yaml("models.yaml")
        self._ai_assistants = self._load_yaml("ai_assistants.yaml")
        self._registered_users = self._load_yaml("users.yaml")
        logger.info("所有配置文件加载完成")

    def _load_yaml(self, filename: str) -> dict:
        filepath = self.config_dir / filename
        if not filepath.exists():
            logger.warning(f"配置文件不存在: {filepath}")
            return {}
        with open(filepath, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        data = self._resolve_env_vars(data)
        return data

    def _resolve_env_vars(self, obj: Any) -> Any:
        """递归替换 ${ENV_VAR} 为环境变量值"""
        if isinstance(obj, str):
            if obj.startswith("${") and obj.endswith("}"):
                env_key = obj[2:-1]
                value = os.environ.get(env_key, "")
                if not value:
                    logger.warning(f"环境变量未设置: {env_key}")
                return value
            return obj
        elif isinstance(obj, dict):
            return {k: self._resolve_env_vars(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self._resolve_env_vars(item) for item in obj]
        return obj

    def reload(self):
        """热加载所有配置"""
        self._load_all()
        logger.info("配置已热加载")

    # ---- 属性访问 ----

    @property
    def settings(self) -> dict:
        return self._settings

    @property
    def models(self) -> dict:
        return self._models

    @property
    def ai_assistants(self) -> dict:
        return self._ai_assistants

    # ---- 便捷方法 ----

    def get(self, section: str, key: str = None, default: Any = None) -> Any:
        """从 settings 中获取配置值，支持 section.key 路径"""
        data = self._settings.get(section, {})
        if key is None:
            return data if data else default
        if isinstance(data, dict):
            return data.get(key, default)
        return default

    def get_model_config(self, model_key: str) -> Optional[dict]:
        """获取指定 model_key 的完整模型配置"""
        models = self._models.get("models", {})
        cfg = models.get(model_key)
        if cfg is None:
            logger.warning(f"未找到模型配置: {model_key}")
        return cfg

    def get_default_model_key(self, scene: str) -> str:
        """获取场景对应的默认模型 key"""
        defaults = self._models.get("defaults", {})
        return defaults.get(scene, defaults.get("general", "qwen3-1.7b-local"))

    def get_ai_assistants(self) -> list:
        """获取所有 AI 助手配置"""
        return self._ai_assistants.get("ai_assistants", [])

    def reload_ai_assistants(self):
        """仅热重载 ai_assistants.yaml，不影响其他配置"""
        self._ai_assistants = self._load_yaml("ai_assistants.yaml")
        logger.info("ai_assistants.yaml 已热重载")

    def get_registered_users_config(self) -> list:
        """获取所有注册用户的补充配置（patterns、description 等）"""
        return self._registered_users.get("registered_users", [])

    def reload_registered_users(self):
        """仅热重载 users.yaml，不影响其他配置"""
        self._registered_users = self._load_yaml("users.yaml")
        logger.info("users.yaml 已热重载")
