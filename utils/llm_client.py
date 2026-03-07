"""
LLM 客户端 - 统一使用 openai Python SDK
支持 Ollama 本地模型和硅基流动等 OpenAI 兼容云端接口
支持运行时模型切换和自动 fallback
"""

import time
from typing import List, Dict, Optional, Any

from openai import OpenAI

from utils.logger import logger


class LLMClient:
    """
    LLM 调用客户端
    统一使用 openai SDK 调用 Ollama 本地和云端 OpenAI 兼容接口
    """

    def __init__(self, config_loader):
        """
        Args:
            config_loader: ConfigLoader 实例，提供模型配置
        """
        self._config_loader = config_loader
        self._clients: Dict[str, OpenAI] = {}  # model_key → OpenAI client 缓存

    def _get_client(self, model_key: str) -> Optional[OpenAI]:
        """获取或创建 OpenAI 客户端（按 base_url+api_key 缓存）"""
        if model_key in self._clients:
            return self._clients[model_key]

        cfg = self._config_loader.get_model_config(model_key)
        if cfg is None:
            return None

        client = OpenAI(
            base_url=cfg["base_url"],
            api_key=cfg.get("api_key", "ollama"),
        )
        self._clients[model_key] = client
        return client

    def call(self, messages: List[Dict[str, str]],
             model_key: str = None,
             scene: str = "general",
             tools: list = None,
             retry_times: int = 2,
             **kwargs) -> Optional[Any]:
        """
        调用 LLM

        Args:
            messages: OpenAI 格式的消息列表
            model_key: 指定模型 key（优先级高于 scene）
            scene: 使用场景，从 defaults 查找对应模型
            tools: OpenAI function calling 工具列表
            retry_times: 重试次数
            **kwargs: 额外参数传递给 API（tool_choice, response_format 等）

        Returns:
            OpenAI ChatCompletion 响应对象，失败返回 None
        """
        if model_key is None:
            model_key = self._config_loader.get_default_model_key(scene)

        result = self._call_with_key(messages, model_key, tools, retry_times, **kwargs)

        # 主模型失败时尝试 fallback
        if result is None:
            fallback_key = self._config_loader.get_default_model_key("fallback")
            if fallback_key != model_key:
                logger.warning(f"模型 {model_key} 调用失败，尝试 fallback: {fallback_key}")
                result = self._call_with_key(messages, fallback_key, tools, retry_times, **kwargs)

        return result

    def _call_with_key(self, messages: List[Dict[str, str]],
                       model_key: str, tools: list = None,
                       retry_times: int = 2, **kwargs) -> Optional[Any]:
        """使用指定 model_key 调用 LLM"""
        cfg = self._config_loader.get_model_config(model_key)
        if cfg is None:
            logger.error(f"模型配置不存在: {model_key}")
            return None

        client = self._get_client(model_key)
        if client is None:
            return None

        create_kwargs = {
            "model": cfg["model"],
            "messages": messages,
        }

        # 可选参数
        if cfg.get("temperature") is not None:
            create_kwargs["temperature"] = cfg["temperature"]
        if cfg.get("max_tokens") is not None:
            create_kwargs["max_tokens"] = cfg["max_tokens"]
        if cfg.get("top_p") is not None:
            create_kwargs["top_p"] = cfg["top_p"]

        # 工具调用
        if tools:
            create_kwargs["tools"] = tools
            if kwargs.get("tool_choice") is not None:
                create_kwargs["tool_choice"] = kwargs["tool_choice"]

        # 响应格式
        if kwargs.get("response_format") is not None:
            create_kwargs["response_format"] = kwargs["response_format"]

        # 重试调用
        for attempt in range(retry_times + 1):
            try:
                response = client.chat.completions.create(**create_kwargs)
                return response
            except Exception as e:
                logger.warning(f"LLM 调用失败 [{model_key}] (第{attempt + 1}次): {e}")
                if attempt < retry_times:
                    time.sleep(1)

        logger.error(f"LLM 调用最终失败: {model_key}")
        return None

    def call_text(self, messages: List[Dict[str, str]],
                  model_key: str = None,
                  scene: str = "general",
                  **kwargs) -> Optional[str]:
        """调用 LLM 并直接返回文本内容（便捷方法）"""
        response = self.call(messages, model_key=model_key, scene=scene, **kwargs)
        if response and response.choices:
            return response.choices[0].message.content
        return None
