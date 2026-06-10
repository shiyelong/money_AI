"""
Big-Pickle Proxy LLM Server
============================
把 Agent 的 LLM 调用转发给我（big-pickle model），
让 Agent 用我当脑子思考问题。

启动:
    python -m core.llm_proxy

然后在另一个终端跑 Agent:
    DEEPSEEK_API_KEY=anything python -m agent.main --cycles 1

Agent 配置指向这个本地代理:
    SURVIVAL_LLM_URL=http://127.0.0.1:9997/v1/chat/completions
"""

import json
import os
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

PROXY_PORT = 9997


class ProxyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/v1/models":
            self._json_response({
                "data": [{"id": "big-pickle-proxy", "object": "model"}]
            })
        else:
            self._json_response({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/v1/chat/completions":
            self._handle_chat()
        else:
            self._json_response({"error": "not found"}, 404)

    def _handle_chat(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(content_length))

        msgs = body.get("messages", [])
        model = body.get("model", "unknown")
        temperature = body.get("temperature", 0.3)
        max_tokens = body.get("max_tokens", 4096)
        json_mode = body.get("response_format", {}).get("type") == "json_object"

        # 提取 system 和 user message
        system_prompt = ""
        user_msg = ""
        for m in msgs:
            if m["role"] == "system":
                system_prompt = m["content"]
            elif m["role"] == "user":
                user_msg = m["content"]

        # 组合完整提示词
        full_prompt = system_prompt + "\n\n" + user_msg if system_prompt else user_msg

        print(f"\n{'='*60}")
        print(f"[Proxy] Model: {model}")
        print(f"[Proxy] JSON mode: {json_mode}")
        print(f"[Proxy] Prompt length: {len(full_prompt)} chars")
        print(f"{'='*60}")

        # 保存请求到文件，等待响应
        req_file = "/tmp/llm_proxy_request.json"
        with open(req_file, "w") as f:
            json.dump({
                "prompt": full_prompt,
                "system": system_prompt,
                "user_msg": user_msg,
                "json_mode": json_mode,
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }, f, ensure_ascii=False, indent=2)

        print(f"[Proxy] 请求已保存到 {req_file}")
        print(f"[Proxy] 请把下面内容发给 big-pickle:")
        print()
        print(f"  {'─'*56}")
        # Show a readable preview of what to ask
        preview = full_prompt[:500]
        print(f"  {preview}")
        if len(full_prompt) > 500:
            print(f"  ... (共 {len(full_prompt)} 字符)")
        print(f"  {'─'*56}")
        print()

        # 等待响应写入
        resp_file = "/tmp/llm_proxy_response.json"
        print(f"[Proxy] ⏳ 等待响应写入 {resp_file} ...")
        print(f"[Proxy] 请在聊天中粘贴上面的提示词，然后把回复写入:")
        print(f"       echo '你的回复' > {resp_file}")
        print()

        # 轮询等待响应文件
        import time
        waited = 0
        while not os.path.exists(resp_file):
            time.sleep(2)
            waited += 2
            if waited % 10 == 0:
                print(f"[Proxy] 等待中... ({waited}s)")
            if waited > 600:
                self._json_response({
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "error": "timeout",
                                "message": "等待 big-pickle 响应超时"
                            }) if json_mode else "请求超时，请重试"
                        }
                    }]
                })
                print("[Proxy] ❌ 超时")
                return

        # 读取响应
        with open(resp_file, "r") as f:
            response_text = f.read().strip()

        os.remove(resp_file)

        print(f"[Proxy] ✅ 收到响应 ({len(response_text)} chars)")
        print(f"[Proxy] 回复内容预览: {response_text[:100]}...")

        self._json_response({
            "id": "chatcmpl-proxy",
            "object": "chat.completion",
            "model": model,
            "choices": [{
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": response_text,
                },
                "finish_reason": "stop"
            }],
            "usage": {
                "prompt_tokens": len(full_prompt) // 4,
                "completion_tokens": len(response_text) // 4,
                "total_tokens": (len(full_prompt) + len(response_text)) // 4,
            }
        })

    def _json_response(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))

    def log_message(self, format, *args):
        pass  # 静默日志


def main():
    port = int(os.environ.get("PROXY_PORT", PROXY_PORT))
    server = HTTPServer(("127.0.0.1", port), ProxyHandler)
    print(f"🚀 Big-Pickle Proxy LLM Server")
    print(f"   地址: http://127.0.0.1:{port}")
    print(f"   端点: POST /v1/chat/completions")
    print()
    print(f"使用方法:")
    print(f"   export SURVIVAL_LLM_URL=http://127.0.0.1:{port}/v1/chat/completions")
    print(f"   export DEEPSEEK_API_KEY=anything")
    print(f"   python -m agent.main --cycles 1")
    print()
    print(f"工作流程:")
    print(f"  1. Agent 发请求 → 本代理拦截")
    print(f"  2. 你复制提示词 → 发给 big-pickle")
    print(f"  3. big-pickle 回复 → 你写入文件")
    print(f"  4. 代理把响应返回给 Agent → 继续执行")
    print(f"  {'─'*50}")
    server.serve_forever()


if __name__ == "__main__":
    main()
