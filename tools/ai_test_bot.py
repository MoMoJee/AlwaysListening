"""
AI 助手测试程序 - 外部 AI 模拟器
完全模拟外部 AI 助手，通过 VoiceIntentSystem 对外接口接入并交互。

工作流:
  1. 启动 HTTP 服务器，监听 Webhook 回调
  2. 收到触发后，查询 /api/v1/dialogues/{group_id}/context 获取对话上下文
  3. 调用 LLM 生成回复
  4. 通过 POST /api/v1/ai-speak 将回复注入系统

使用:
  python tools/ai_test_bot.py [--api-url http://localhost:8000] [--port 8080] [--ai-id ai_001] [--model qwen2.5-qwq-turbo-openrouter]

配置说明:
  --api-url   VoiceIntentSystem API 地址 (默认: http://localhost:8000)
  --port      本 Bot 监听端口，用于接收 Webhook 回调 (默认: 8080)
  --ai-id     模拟的 AI 助手 ID (默认: ai_001)
  --model     LLM 模型 key，对应 config/models.yaml 中的配置 (默认: qwen2.5-qwq-turbo-openrouter)
"""

import argparse
import json
import sys
import os
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

# 确保项目根目录在 sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

try:
    import requests
except ImportError:
    print("请安装 requests: pip install requests")
    sys.exit(1)

from utils.config_loader import ConfigLoader
from utils.llm_client import LLMClient


class AITestBot:
    """AI 助手模拟器"""

    def __init__(self, api_url: str, ai_id: str, model_key: str):
        self.api_url = api_url.rstrip("/")
        self.ai_id = ai_id
        self.model_key = model_key

        # 加载配置和 LLM 客户端
        self._config = ConfigLoader()
        self._llm = LLMClient(self._config)

        # 获取 AI 助手名称
        assistants = self._config.get_ai_assistants()
        self.ai_name = ai_id
        for a in assistants:
            if a["ai_id"] == ai_id:
                self.ai_name = a.get("name", ai_id)
                break

        print(f"[Bot] AI 助手: {self.ai_name} ({self.ai_id})")
        print(f"[Bot] API 地址: {self.api_url}")
        print(f"[Bot] LLM 模型: {self.model_key}")

    def handle_webhook(self, payload: dict):
        """处理 Webhook 回调"""
        trigger = payload.get("trigger_segment", {})
        group_id = payload.get("group_id")
        target_users = payload.get("target_users", [])
        speaker_id = trigger.get("speaker_id", "unknown")
        transcript = trigger.get("transcript", "")

        print(f"\n{'='*50}")
        print(f"[Webhook] 收到触发!")
        print(f"  说话人: {speaker_id}")
        print(f"  内容: {transcript}")
        print(f"  对话组: {group_id}")
        print(f"  目标用户: {target_users}")

        # 1. 获取对话上下文
        context = self._fetch_context(group_id, payload.get("dialogue_context", []))

        # 2. 调用 LLM 生成回复
        reply = self._generate_reply(context, speaker_id, transcript)
        if not reply:
            print("[Bot] LLM 未能生成回复")
            return

        print(f"[Bot] 生成回复: {reply}")

        # 3. 注入回复到系统
        self._inject_reply(reply, group_id, target_users)

    def _fetch_context(self, group_id: str, fallback_context: list) -> list:
        """获取对话上下文"""
        if group_id:
            try:
                resp = requests.get(
                    f"{self.api_url}/api/v1/dialogues/{group_id}/context",
                    timeout=5,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    segments = data.get("context", [])
                    if segments:
                        print(f"[Bot] 获取到 {len(segments)} 条对话上下文")
                        return segments
            except Exception as e:
                print(f"[Bot] 获取上下文失败: {e}")

        if fallback_context:
            print(f"[Bot] 使用 Webhook 携带的 {len(fallback_context)} 条上下文")
            return fallback_context

        return []

    def _generate_reply(self, context: list, speaker_id: str, transcript: str) -> str:
        """调用 LLM 生成回复"""
        # 构建对话历史
        history = ""
        for seg in context[-10:]:  # 最近10条
            spk = seg.get("speaker_id", "unknown")
            text = seg.get("transcript", "")
            if spk == self.ai_id:
                history += f"{self.ai_name}: {text}\n"
            else:
                history += f"{spk}: {text}\n"

        system_prompt = (
            f"你是{self.ai_name}，一个友好、有帮助的AI助手。\n"
            f"用户正在与你对话，请根据对话上下文给出简洁、自然的中文回复。\n"
            f"不要重复用户的话，直接回答问题或回应。回复简洁明了，像朋友聊天一样。"
        )

        user_prompt = f"对话记录:\n{history}\n{speaker_id} 刚才说: {transcript}\n\n请回复:"

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        try:
            reply = self._llm.call_text(messages, model_key=self.model_key, scene="general")
            if reply:
                # 清理回复（去除可能的思考标签）
                reply = reply.strip()
                if "<think>" in reply:
                    import re
                    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL).strip()
                return reply
        except Exception as e:
            print(f"[Bot] LLM 调用失败: {e}")

        return None

    def _inject_reply(self, text: str, group_id: str, target_users: list):
        """通过 /api/v1/ai-speak 注入回复"""
        payload = {
            "ai_id": self.ai_id,
            "text": text,
            "group_id": group_id,
            "target_users": target_users,
        }
        try:
            resp = requests.post(
                f"{self.api_url}/api/v1/ai-speak",
                json=payload,
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                print(f"[Bot] 回复已注入: segment_id={data.get('segment_id')}")
            else:
                print(f"[Bot] 注入失败: {resp.status_code} - {resp.text}")
        except Exception as e:
            print(f"[Bot] 注入请求失败: {e}")


def create_webhook_handler(bot: AITestBot):
    """创建 Webhook HTTP 请求处理器"""

    class WebhookHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            content_length = int(self.headers.get("Content-Length", 0))
            if content_length > 1_000_000:  # 限制 1MB
                self.send_response(413)
                self.end_headers()
                return

            body = self.rfile.read(content_length)
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error": "invalid json"}')
                return

            # 异步处理，立即返回
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "received"}).encode())

            # 在后台线程处理
            threading.Thread(target=bot.handle_webhook, args=(payload,), daemon=True).start()

        def log_message(self, format, *args):
            pass  # 静默 HTTP 日志

    return WebhookHandler


def main():
    parser = argparse.ArgumentParser(description="AI 助手测试程序 - 外部 AI 模拟器")
    parser.add_argument("--api-url", default="http://localhost:8000", help="VoiceIntentSystem API 地址")
    parser.add_argument("--port", type=int, default=8080, help="Webhook 监听端口")
    parser.add_argument("--ai-id", default="ai_001", help="AI 助手 ID")
    parser.add_argument("--model", default="qwen2.5-qwq-turbo-openrouter", help="LLM 模型 key")
    args = parser.parse_args()

    bot = AITestBot(api_url=args.api_url, ai_id=args.ai_id, model_key=args.model)

    # 检查连接
    try:
        resp = requests.get(f"{args.api_url}/health", timeout=5)
        if resp.status_code == 200:
            print(f"[Bot] ✓ 已连接到 VoiceIntentSystem")
        else:
            print(f"[Bot] ⚠ API 返回 {resp.status_code}")
    except Exception:
        print(f"[Bot] ⚠ 无法连接到 {args.api_url}，请确保系统已启动")

    # 检查 ai_assistants.yaml 中的 callback_url 是否指向本 Bot
    print(f"\n[Bot] 请确保 config/ai_assistants.yaml 中 {args.ai_id} 的 callback_url 指向:")
    print(f"       http://localhost:{args.port}/webhook/{args.ai_id}")
    print(f"\n[Bot] 启动 Webhook 服务器 (端口 {args.port})...")
    print(f"[Bot] 等待 VoiceIntentSystem 触发...\n")

    handler_class = create_webhook_handler(bot)
    server = HTTPServer(("0.0.0.0", args.port), handler_class)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Bot] 已退出")
        server.server_close()


if __name__ == "__main__":
    main()
