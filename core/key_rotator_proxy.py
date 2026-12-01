"""
Kimi Code API Key 轮询代理
监听本地 18790 端口，在多个 API Key 之间轮询转发请求
网络不通时自动切换下一个 Key，全部失败时兜底走 Kimi 开放平台
"""

import json
import os
import threading
import logging
import sys
import requests
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [Proxy] %(message)s',
    datefmt='%H:%M:%S'
)
log = logging.getLogger(__name__)

TARGET_BASE = "https://api.kimi.com/coding/v1"
LOCAL_PORT = 18790

API_KEYS = [
    "",
    "",
]

# 兜底：Kimi 开放平台
FALLBACK_BASE  = "https://api.moonshot.cn/v1"
FALLBACK_KEY   = os.environ.get("MOONSHOT_API_KEY", "")
FALLBACK_MODEL = "kimi-k2.5"

SKIP_REQUEST_HEADERS  = {'host', 'authorization', 'content-length'}
SKIP_RESPONSE_HEADERS = {'transfer-encoding', 'connection', 'content-encoding'}


class KeyRotator:
    def __init__(self, keys):
        self._keys = list(keys)
        self._lock  = threading.Lock()
        self._index = 0

    def get_and_advance(self):
        """获取当前 Key 并推进到下一个（round-robin）"""
        with self._lock:
            key = self._keys[self._index]
            self._index = (self._index + 1) % len(self._keys)
            return key

    def __len__(self):
        return len(self._keys)


rotator = KeyRotator(API_KEYS)


class ProxyHandler(BaseHTTPRequestHandler):

    def do_POST(self):
        self._proxy()

    def do_GET(self):
        self._proxy()

    def _proxy(self):
        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length) if content_length else None

        headers = {
            k: v for k, v in self.headers.items()
            if k.lower() not in SKIP_REQUEST_HEADERS
        }

        url = TARGET_BASE + self.path
        max_attempts = len(rotator)

        for attempt in range(max_attempts):
            key = rotator.get_and_advance()
            headers['Authorization'] = f'Bearer {key}'

            try:
                resp = requests.request(
                    self.command,
                    url,
                    headers=headers,
                    data=body,
                    timeout=120,
                    stream=True,
                    allow_redirects=True,
                )

                self.send_response(resp.status_code)
                for k, v in resp.headers.items():
                    if k.lower() not in SKIP_RESPONSE_HEADERS:
                        self.send_header(k, v)
                self.end_headers()

                for chunk in resp.iter_content(chunk_size=4096):
                    if chunk:
                        self.wfile.write(chunk)

                log.info(f"{resp.status_code} {self.command} {self.path} key=...{key[-8:]}")
                return

            except Exception as e:
                log.warning(f"key ...{key[-8:]} 不可达 (attempt {attempt + 1}/{max_attempts}): {e}, 切换下一个 key")
                continue

        # 所有 Kimi Code Key 均不可达，兜底走开放平台
        log.warning("所有 Kimi Code Key 不可达，兜底走 Kimi 开放平台")
        self._fallback(headers, body)

    def _fallback(self, headers, body):
        fb_headers = dict(headers)
        fb_headers['Authorization'] = f'Bearer {FALLBACK_KEY}'

        # 替换请求体中的 model
        fb_body = body
        if body:
            try:
                payload = json.loads(body)
                payload['model'] = FALLBACK_MODEL
                fb_body = json.dumps(payload).encode()
                fb_headers['Content-Length'] = str(len(fb_body))
            except Exception:
                pass

        url = FALLBACK_BASE + self.path
        try:
            resp = requests.request(
                self.command,
                url,
                headers=fb_headers,
                data=fb_body,
                timeout=120,
                stream=True,
                allow_redirects=True,
            )

            self.send_response(resp.status_code)
            for k, v in resp.headers.items():
                if k.lower() not in SKIP_RESPONSE_HEADERS:
                    self.send_header(k, v)
            self.end_headers()

            for chunk in resp.iter_content(chunk_size=4096):
                if chunk:
                    self.wfile.write(chunk)

            log.info(f"{resp.status_code} {self.command} {self.path} [fallback] key=...{FALLBACK_KEY[-8:]}")

        except Exception as e:
            log.error(f"兜底也失败: {e}")
            try:
                self.send_response(502)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': f'All keys unreachable including fallback: {e}'}).encode())
            except Exception:
                pass

    def log_message(self, format, *args):
        pass  # 统一由 log.info 输出


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    server = ThreadingHTTPServer(('127.0.0.1', LOCAL_PORT), ProxyHandler)
    log.info(f"启动在 http://127.0.0.1:{LOCAL_PORT}")
    log.info(f"管理 {len(API_KEYS)} 个 API Key，转发到 {TARGET_BASE}")
    for i, k in enumerate(API_KEYS):
        log.info(f"  Key {i + 1}: ...{k[-16:]}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("代理已停止")
