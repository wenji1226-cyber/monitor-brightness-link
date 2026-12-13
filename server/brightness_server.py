#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
显示器亮度手机遥控 / 自动化接口
------------------------------------------------
依赖：screen_brightness_control（已装）
前台运行：双击「启动手机遥控.cmd」
后台自启：由「启动项」里的快捷方式以 pythonw 运行（无窗口），日志见 brightness_server.log

手机浏览器打开：http://<本机IP>:8770
自动化接口（Tasker / MacroDroid / 任意脚本）：
    GET /set?v=40      设置亮度 0-100，返回 "OK 40"
    GET /api/state     返回 {"brightness":40,...}
    GET /api/fade?v=40 平滑过渡
    GET /app-version   当前提供的 APK 版本
"""
import glob
import json
import os
import re
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import screen_brightness_control as sbc

PORT = 8770
DISPLAY = 0          # 0 = 第一个显示器
METHOD = "vcp"       # DDC/CI
_lock = threading.Lock()
_state = {"v": None, "err": ""}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(BASE_DIR, "brightness_server.log")


def _log_line(msg):
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 512 * 1024:
            try:
                os.replace(LOG_PATH, LOG_PATH + ".1")
            except Exception:
                open(LOG_PATH, "w").close()
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def say(msg):
    """pythonw 下 sys.stdout 为 None，print 会抛异常，这里统一兜住。"""
    _log_line(msg)
    try:
        print(msg)
    except Exception:
        pass


def read_v():
    try:
        r = sbc.get_brightness(method=METHOD, display=DISPLAY)
        if isinstance(r, list):
            r = r[0] if r else None
        return int(r) if r is not None else None
    except Exception as e:
        _state["err"] = "%s: %s" % (type(e).__name__, e)
        return None


def write_v(v, fade=False):
    v = max(0, min(100, int(v)))
    with _lock:
        if fade:
            try:
                sbc.fade_brightness(v, method=METHOD, display=DISPLAY, interval=0.03, step=2)
            except Exception:
                sbc.set_brightness(v, method=METHOD, display=DISPLAY)
        else:
            sbc.set_brightness(v, method=METHOD, display=DISPLAY)
        _state["v"] = v
        _state["err"] = ""
    return v


def monitor_name():
    try:
        info = sbc.list_monitors_info()
        if info:
            return info[0].get("name") or "Unknown"
    except Exception:
        pass
    return "Unknown"


PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="theme-color" content="#111214">
<title>显示器亮度</title>
<style>
  :root{
    --bg:#f4f5f7; --card:#ffffff; --fg:#14161a; --sub:#6b7280;
    --line:#e3e6ea; --accent:#2f6bff; --fill:#2f6bff;
  }
  @media (prefers-color-scheme: dark){
    :root{ --bg:#111214; --card:#1a1c1f; --fg:#f2f4f7; --sub:#8b929c;
           --line:#2a2d31; --accent:#5b8cff; --fill:#5b8cff; }
  }
  *{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
  body{margin:0;padding:20px 16px 32px;background:var(--bg);color:var(--fg);
       font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
       min-height:100vh;display:flex;flex-direction:column;gap:18px}
  .mon{font-size:12px;color:var(--sub);letter-spacing:.02em}
  .big{display:flex;align-items:baseline;gap:6px;margin-top:-4px}
  .big b{font-size:64px;font-weight:500;line-height:1;font-variant-numeric:tabular-nums}
  .big span{font-size:18px;color:var(--sub)}
  .card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:18px 16px}
  input[type=range]{-webkit-appearance:none;width:100%;height:44px;background:transparent;margin:0}
  input[type=range]::-webkit-slider-runnable-track{height:8px;border-radius:4px;background:var(--line)}
  input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:30px;height:30px;border-radius:50%;
    background:var(--fill);border:3px solid var(--card);margin-top:-11px;box-shadow:0 1px 4px rgba(0,0,0,.25)}
  .row{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
  button{font:inherit;font-size:14px;padding:14px 0;border-radius:12px;border:1px solid var(--line);
    background:var(--card);color:var(--fg);cursor:pointer;transition:transform .06s}
  button:active{transform:scale(.97)}
  .step{display:grid;grid-template-columns:1fr 1fr;gap:10px}
  .step button{font-size:22px}
  .bar{display:flex;gap:10px}
  .bar button{flex:1}
  .foot{font-size:12px;color:var(--sub);text-align:center;margin-top:auto}
  .err{color:#e5484d;font-size:12px;min-height:16px}
</style>
</head>
<body>
  <div>
    <div class="mon" id="mon">连接中…</div>
    <div class="big"><b id="val">--</b><span>%</span></div>
  </div>

  <div class="card">
    <input id="sld" type="range" min="0" max="100" step="1" value="50">
  </div>

  <div class="step">
    <button onclick="nudge(-5)">− 5</button>
    <button onclick="nudge(5)">+ 5</button>
  </div>

  <div class="row">
    <button onclick="preset(15)">夜间</button>
    <button onclick="preset(35)">舒适</button>
    <button onclick="preset(60)">白天</button>
    <button onclick="preset(100)">全亮</button>
  </div>

  <div class="err" id="err"></div>
  <div class="foot">本页由 PC 上的 brightness_server.py 提供 · <a href="/app.apk?v=3" style="color:var(--accent);text-decoration:none">安装安卓 App</a></div>

<script>
const sld = document.getElementById('sld');
const val = document.getElementById('val');
const err = document.getElementById('err');
let dragging = false, pending = null, timer = null;
let lastSent = null;

function paint(v){ val.textContent = v; if(!dragging) sld.value = v; }

async function api(path){
  const r = await fetch(path, {cache:'no-store'});
  if(!r.ok) throw new Error('HTTP ' + r.status);
  return r.text();
}

function send(v){
  lastSent = v;
  api('/set?v=' + v).catch(e => { err.textContent = '发送失败: ' + e.message; });
}

function queue(v){
  pending = v;
  if(timer) clearTimeout(timer);
  timer = setTimeout(() => { if(pending !== null){ send(pending); pending = null; } }, 90);
}

sld.addEventListener('input', () => {
  dragging = true;
  const v = parseInt(sld.value, 10);
  val.textContent = v;
  queue(v);
});
sld.addEventListener('change', () => {
  dragging = false;
  send(parseInt(sld.value, 10));
});

function nudge(d){
  const v = Math.max(0, Math.min(100, parseInt(sld.value,10) + d));
  paint(v); send(v);
}
function preset(v){ paint(v); send(v); }

async function poll(){
  try{
    const s = await (await fetch('/api/state', {cache:'no-store'})).json();
    if(s.monitor) document.getElementById('mon').textContent = '已连接 · ' + s.monitor;
    if(typeof s.brightness === 'number' && !dragging && pending === null && s.brightness !== lastSent){
      paint(s.brightness);
    }
    err.textContent = s.error ? ('显示器报错: ' + s.error) : '';
  }catch(e){
    document.getElementById('mon').textContent = '已断开，稍后重试…';
  }
}
poll(); setInterval(poll, 2500);
</script>
</body>
</html>"""


class Server(ThreadingHTTPServer):
    # 必须保留 reuse，否则关闭后 TIME_WAIT 会让重启绑定失败；
    # 重复实例改由 main() 里的 already_running() 探测拦截。
    allow_reuse_address = True
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    server_version = "BrightnessRemote/1.2"

    def log_message(self, fmt, *args):
        try:
            line = fmt % args
        except Exception:
            line = str(fmt)
        if "/api/state" in line:
            return          # 手机 App / 页面每几秒轮询一次，不记，避免日志爆炸
        say("%s %s" % (self.address_string(), line))

    def _send(self, code, body, ctype="text/plain; charset=utf-8"):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = u.path

        if p in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")

        if p in ("/app.apk", "/app-version"):
            files = sorted(glob.glob(os.path.join(BASE_DIR, "亮度联动-v*.apk")))
            if not files:
                files = sorted(glob.glob(os.path.join(BASE_DIR, "亮度联动.apk")))
            if not files:
                return self._send(404, "apk not found; put the apk next to this script")
            fp = max(files, key=os.path.getmtime)
            m = re.search(r"-v([0-9.]+)\.apk$", os.path.basename(fp))
            build = m.group(1) if m else "1.0"
            if p == "/app-version":
                return self._send(200, json.dumps(
                    {"build": build, "bytes": os.path.getsize(fp)}),
                    "application/json; charset=utf-8")
            with open(fp, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store, must-revalidate")
            self.send_header("X-App-Build", build)
            self.send_header("Content-Disposition",
                             'attachment; filename="MonitorLink-%s.apk"' % build)
            self.end_headers()
            self.wfile.write(data)
            say("served apk build=%s bytes=%d" % (build, len(data)))
            return

        if p in ("/set", "/api/set", "/api/fade"):
            raw = (q.get("v") or q.get("value") or [None])[0]
            if raw is None:
                return self._send(400, "missing v")
            try:
                v = int(raw)
            except ValueError:
                return self._send(400, "v must be int 0-100")
            try:
                done = write_v(v, fade=(p == "/api/fade"))
                return self._send(200, "OK %d" % done)
            except Exception as e:
                return self._send(503, "ERR %s: %s" % (type(e).__name__, e))

        if p == "/api/state":
            body = json.dumps({
                "brightness": read_v(),
                "monitor": monitor_name(),
                "error": _state["err"],
                "time": time.time(),
            }, ensure_ascii=False)
            return self._send(200, body, "application/json; charset=utf-8")

        return self._send(404, "not found")


def lan_ip():
    """优先返回真正的局域网地址；代理的 TUN 网卡(10.20.x)不能用于手机访问。"""
    try:
        out = subprocess.run(["ipconfig"], capture_output=True, text=True,
                             encoding="gbk", errors="ignore").stdout
        cands = re.findall(r"IPv4[^:]*:\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", out)
        for c in cands:
            if c.startswith("192.168."):
                return c
        for c in cands:
            if not c.startswith("127.") and not c.startswith("169.254."):
                return c
    except Exception:
        pass
    return "127.0.0.1"


def already_running():
    try:
        s = socket.create_connection(("127.0.0.1", PORT), timeout=0.8)
        s.settimeout(0.8)
        s.sendall(b"GET /api/state HTTP/1.0\r\n\r\n")
        head = s.recv(64)
        s.close()
        return b"200" in head.split(b"\r\n")[0]
    except Exception:
        return False


def main():
    say("start: monitor=%s brightness=%s" % (monitor_name(), read_v()))
    if already_running():
        say("skip: 8770 已有实例在运行，本次退出")
        return
    try:
        httpd = Server(("0.0.0.0", PORT), Handler)
    except OSError as e:
        say("bind %d failed: %s (可能已有一个实例在运行)" % (PORT, e))
        return
    say("listening: http://%s:%d" % (lan_ip(), PORT))
    httpd.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        say("stopped by user")
    except Exception:
        import traceback
        _log_line("FATAL\n" + traceback.format_exc())
