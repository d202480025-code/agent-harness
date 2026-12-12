#!/usr/bin/env python3
"""只读提供看板网页（build.py 生成的 site/）。

绑定地址取配置 `bind`（默认 127.0.0.1，只本机能看）：
  - 写具体 IP：只绑定该地址（例如 VPN/内网网卡的地址）
  - 写 "tailscale"：启动时用 `tailscale ip -4` 取本机 Tailscale 地址并只绑定它；还没起来时每 10 秒重试
不要绑 0.0.0.0 暴露到公网：页面里有任务和项目状态。端口取配置 `port`，默认 8787。
"""
import functools
import json
import os
import subprocess
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

AGENT_HOME = os.path.expanduser(os.environ.get("AGENT_HOME", "~/agent-harness"))
_cfg_path = os.environ.get("BOARD_CONFIG", os.path.join(AGENT_HOME, "board", "config.json"))
CFG = json.load(open(_cfg_path, encoding="utf-8")) if os.path.exists(_cfg_path) else {}
HOME = os.path.expanduser(os.environ.get("BOARD_HOME") or CFG.get("home", os.path.join(AGENT_HOME, "board")))
SITE = os.path.join(HOME, "site")
PORT = int(CFG.get("port", 8787))
BIND = CFG.get("bind", "127.0.0.1")
TS_CANDIDATES = ["/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale",
                 "/Applications/Tailscale.app/Contents/MacOS/Tailscale", "tailscale"]


def bind_addr():
    if BIND != "tailscale":
        return BIND
    for exe in TS_CANDIDATES:
        try:
            out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=10).stdout.split()
            if out:
                return out[0]
        except Exception:
            continue
    return None


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def list_directory(self, path):  # 不列目录
        self.send_error(404)
        return None

    def log_message(self, fmt, *args):  # 不记每个请求，免得日志无限长
        pass


def main():
    while True:
        ip = bind_addr()
        if ip:
            try:
                srv = ThreadingHTTPServer((ip, PORT), functools.partial(Handler, directory=SITE))
                break
            except OSError as e:
                print("绑定 %s:%d 失败：%s" % (ip, PORT, e), file=sys.stderr, flush=True)
        else:
            print("还没拿到绑定地址，10 秒后重试", file=sys.stderr, flush=True)
        time.sleep(10)
    print("看板服务：http://%s:%d/" % (ip, PORT), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
