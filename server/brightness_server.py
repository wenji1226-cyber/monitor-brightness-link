#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
显示器亮度手机遥控 / 自动化接口（Windows + Pop!_OS 通用单文件）
------------------------------------------------
Windows 依赖：screen_brightness_control（已装）
Linux   依赖：系统包 ddcutil（apt install ddcutil，且当前用户需在 i2c 组）
前台运行：Windows 双击「启动手机遥控.cmd」；Linux systemctl --user start brightness-server
后台自启：Windows 注册表 Run(pythonw)；Linux systemd user unit
日志：Windows 脚本同目录 brightness_server.log；Linux ~/.config/brightness_server/

手机浏览器打开：http://<本机IP>:8770
自动化接口（Tasker / MacroDroid / 任意脚本）：
    GET /set?v=40         设置亮度 0-100，返回 "OK 40"
    GET /api/fade?v=40    平滑过渡（Linux 下按 4 步近似）
    GET /api/state        返回 {"brightness":40,"monitor":..,"error":..,"time":..}
    GET /lux?e=18         PC 端按文献曲线算 lux→nits→%，返回 {"lux":..,"pct":..,"nits":..}
    GET /state            诊断 {"platform":..,"bus":..,"last_pct":..,"uptime_s":..}
    GET /app-version      当前提供的 APK 版本
    GET /app.apk          下载同目录最新的「亮度联动-v*.apk」
"""
import glob
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = 8770
IS_WIN = sys.platform.startswith("win")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_lock = threading.Lock()
_state = {"v": None, "err": ""}
START_AT = time.time()

# ---------- lux → 目标 nits → 面板百分比（与复盘文档同一模型）----------
ANCHOR_LUX = [5, 50, 100, 300, 500, 1000, 2000]
ANCHOR_NITS = [20, 45, 80, 120, 140, 200, 300]
MAX_NITS = 350.0
GAMMA = 1.7


def lux_to_pct(lux):
    lux = max(ANCHOR_LUX[0], min(float(lux), ANCHOR_LUX[-1]))
    nits = ANCHOR_NITS[0]
    for i in range(len(ANCHOR_LUX) - 1):
        e0, e1 = ANCHOR_LUX[i], ANCHOR_LUX[i + 1]
        if lux <= e1:
            t = (math.log(lux) - math.log(e0)) / (math.log(e1) - math.log(e0))
            nits = ANCHOR_NITS[i] + t * (ANCHOR_NITS[i + 1] - ANCHOR_NITS[i])
            break
    pct = 100.0 * (nits / MAX_NITS) ** (1.0 / GAMMA)
    return max(0, min(100, int(round(pct))))


# ---------- 路径 / 日志 ----------
def _data_dir():
    if IS_WIN:
        return BASE_DIR          # Windows 维持原样：日志就放脚本旁边
    return os.path.join(os.path.expanduser("~"), ".config", "brightness_server")


DATA_DIR = _data_dir()
LOG_PATH = os.path.join(DATA_DIR, "brightness_server.log")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")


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
        print(msg, flush=True)
    except Exception:
        pass


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    except Exception as e:
        say("config 写入失败: %r" % (e,))


# ---------- 后端：一台屏、两种系统 ----------
def detect_bus(timeout=60.0):
    """Linux：扫 i2c 拿显示器总线号（实测 0.8s，只在缓存缺失时调）"""
    try:
        out = subprocess.run(["ddcutil", "detect"], capture_output=True,
                             text=True, timeout=timeout).stdout
    except Exception as e:
        say("detect 失败: %r" % (e,))
        return None
    m = re.search(r"I2C bus:\s*/dev/i2c-(\d+)", out)
    return int(m.group(1)) if m else None


class Backend(object):
    def __init__(self):
        self.bus = None
        self.last_pct = None
        self.last_write_at = 0.0
        if not IS_WIN:
            self.bus = load_config().get("bus")
            say("Linux 后端启动，缓存 bus=%s" % self.bus)

    def read(self):
        try:
            if IS_WIN:
                import screen_brightness_control as sbc
                r = sbc.get_brightness(method="vcp", display=0)
                if isinstance(r, list):
                    r = r[0] if r else None
                return int(r) if r is not None else None
            bus = self.bus or self._ensure_bus()
            out = subprocess.run(["ddcutil", "getvcp", "10", "--bus", str(bus)],
                                 capture_output=True, text=True, timeout=25).stdout
            m = re.search(r"current value\s*=\s*(\d+)", out)
            return int(m.group(1)) if m else None
        except Exception as e:
            _state["err"] = "%s: %s" % (type(e).__name__, e)
            return None

    def write(self, v, fade=False):
        v = max(0, min(100, int(v)))
        if IS_WIN:
            self._write_win(v, fade)
        else:
            self._write_linux(v, fade)
        self.last_pct = v
        self.last_write_at = time.time()
        _state["v"] = v
        _state["err"] = ""
        return v

    def _write_win(self, v, fade):
        import screen_brightness_control as sbc
        with _lock:
            if fade:
                try:
                    sbc.fade_brightness(v, method="vcp", display=0, interval=0.03, step=2)
                except Exception:
                    sbc.set_brightness(v, method="vcp", display=0)
            else:
                sbc.set_brightness(v, method="vcp", display=0)

    def _ensure_bus(self):
        bus = detect_bus()
        if bus is None:
            raise RuntimeError("未找到可用 i2c 总线（显示器没开 / DDC 被关 / 用户不在 i2c 组）")
        self.bus = bus
        cfg = load_config()
        cfg["bus"] = bus
        save_config(cfg)
        say("已缓存 bus=%d" % bus)
        return bus

    def _write_linux(self, v, fade):
        with _lock:
            bus = self.bus or self._ensure_bus()
            steps = [v]
            if fade:  # ddcutil 单次写入约 0.3–1.5s，分 4 步近似过渡
                cur = self.last_pct if self.last_pct is not None else v
                steps = sorted({int(round(cur + (v - cur) * k / 4.0)) for k in (1, 2, 3, 4)})
                if v not in steps:
                    steps.append(v)
            for s in steps:
                try:
                    r = subprocess.run(["ddcutil", "setvcp", "10", str(s), "--bus", str(bus)],
                                       capture_output=True, text=True, timeout=25)
                except Exception as e:
                    self.bus = None
                    raise RuntimeError("ddcutil 异常: %r" % (e,))
                if r.returncode != 0:
                    self.bus = None
                    raise RuntimeError("ddcutil 返回 %d: %s"
                                       % (r.returncode, (r.stderr or r.stdout).strip()[:160]))


BACKEND = Backend()


# ---------- 写盘合并：手机拖滑块会连发，DDC 一次几百毫秒，必须合并 ----------
class Writer(object):
    def __init__(self, backend, min_interval=0.8, drift_interval=5.0):
        self.b = backend
        self.min_interval = min_interval
        self.drift_interval = drift_interval   # 漂移守护轮询间隔（秒）
        self._pending = None
        self._cv = threading.Condition()
        self._last_val = None      # 最近一次确认落到硬件的值（仅用于减少重复写入）
        self._target = None        # 最近一次请求的目标值；漂移守护用它复位
        self._job = 0
        self._done = 0
        threading.Thread(target=self._loop, daemon=True).start()

    def put(self, v):
        with self._cv:
            self._pending = v
            self._target = v
            self._job += 1
            job = self._job
            self._cv.notify()
        return job

    def wait(self, job, timeout=20.0):
        """给 /set 用：等真正落到硬件再回包，手机立刻看到效果"""
        end = time.time() + timeout
        while time.time() < end:
            with self._cv:
                if self._done >= job:
                    return True
            time.sleep(0.02)
        return False

    def _still_valid(self, v):
        """缓存去重前先核对硬件：_last_val 可能已过期（显示器休眠/唤醒或重新上电后自己回到默认值）。"""
        cur = self.b.read()
        return cur is not None and cur == v

    def _apply(self, v, note=""):
        gap = self.min_interval - (time.time() - self.b.last_write_at)
        if gap > 0:
            time.sleep(gap)
        try:
            self.b.write(v)
            self._last_val = v
            say("set %d%%  ok%s" % (v, note))
        except Exception as e:
            say("set %d%%  failed: %s" % (v, e))
            _state["err"] = str(e)

    def _loop(self):
        while True:
            with self._cv:
                while self._pending is None:
                    self._cv.wait(timeout=self.drift_interval)
                    if self._pending is None and self._target is not None:
                        break
                if self._pending is not None:
                    v = self._pending
                    job = self._job
                    self._pending = None
                else:
                    v = None
                    job = None
            if v is None:
                # 漂移守护：硬件实际值 ≠ 目标值（如显示器唤醒后回到默认 26）→ 重写目标值
                with self._cv:
                    target = self._target
                if target is None:
                    continue
                cur = self.b.read()
                if cur is not None and cur != target:
                    say("drift: hw=%d target=%d -> rewrite" % (cur, target))
                    self._apply(target, " (drift)")
                continue
            if v == self._last_val and self._still_valid(v):
                with self._cv:
                    self._done = max(self._done, job)
                continue
            self._apply(v)
            with self._cv:
                self._done = max(self._done, job)


WRITER = Writer(BACKEND)

_READ_CACHE = {"v": None, "at": 0.0}
_MON_CACHE = {"name": None}


def monitor_name():
    """只查一次：ddcutil detect 要 0.8s，页面每 2.5s 轮询不能每次都扫。"""
    if _MON_CACHE["name"] is not None:
        return _MON_CACHE["name"]
    name = "Unknown"
    try:
        if IS_WIN:
            import screen_brightness_control as sbc
            info = sbc.list_monitors_info()
            if info:
                name = info[0].get("name") or "Unknown"
        else:
            out = subprocess.run(["ddcutil", "detect"], capture_output=True,
                                 text=True, timeout=30).stdout
            m = re.search(r"Model:\s*(\S+)", out)
            if m:
                name = "DDC " + m.group(1)
    except Exception:
        pass
    _MON_CACHE["name"] = name
    return name


def state_v():
    """页面每 2.5s 轮询：刚写过就回缓存值，否则真读并把结果缓存 10s。"""
    if BACKEND.last_pct is not None and time.time() - BACKEND.last_write_at < 30:
        return BACKEND.last_pct
    if time.time() - _READ_CACHE["at"] < 10:
        return _READ_CACHE["v"]
    v = BACKEND.read()
    _READ_CACHE["v"] = v
    _READ_CACHE["at"] = time.time()
    return v if v is not None else BACKEND.last_pct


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
    # 保留 reuse：关闭后 TIME_WAIT 会让重启绑定失败；重复实例由 already_running() 拦截
    allow_reuse_address = True
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    server_version = "BrightnessRemote/2.0"

    def log_message(self, fmt, *args):
        try:
            line = fmt % args
        except Exception:
            line = str(fmt)
        if "/api/state" in line:
            return          # 页面/App 每几秒轮询，不记，避免日志爆炸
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

        if p == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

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
            v = max(0, min(100, v))
            job = WRITER.put(v)
            if p != "/api/fade":
                WRITER.wait(job)
            if _state["err"]:
                return self._send(503, "ERR %s" % _state["err"])
            return self._send(200, "OK %d" % v)

        if p == "/api/state":
            body = json.dumps({
                "brightness": state_v(),
                "monitor": monitor_name(),
                "error": _state["err"],
                "time": time.time(),
            }, ensure_ascii=False)
            return self._send(200, body, "application/json; charset=utf-8")

        if p == "/lux":
            raw = (q.get("e") or q.get("lux") or [None])[0]
            if raw is None:
                return self._send(400, "missing e")
            try:
                lux = float(raw)
            except ValueError:
                return self._send(400, "e must be number")
            pct = lux_to_pct(lux)
            job = WRITER.put(pct)
            WRITER.wait(job)
            say("lux %.1f → %d%%" % (lux, pct))
            return self._send(200, json.dumps({
                "lux": round(lux, 1), "pct": pct,
                "nits": round(MAX_NITS * (pct / 100.0) ** GAMMA, 1)}),
                "application/json; charset=utf-8")

        if p == "/state":
            return self._send(200, json.dumps({
                "platform": sys.platform,
                "port": PORT,
                "bus": BACKEND.bus,
                "last_pct": BACKEND.last_pct,
                "monitor": monitor_name(),
                "uptime_s": int(time.time() - START_AT),
            }), "application/json; charset=utf-8")

        return self._send(404, "not found")


def lan_ip():
    """优先真正的局域网地址；代理 TUN 网卡(10.x/172.x) 不能给手机用。"""
    try:
        if IS_WIN:
            out = subprocess.run(["ipconfig"], capture_output=True, text=True,
                                 encoding="gbk", errors="ignore").stdout
            cands = re.findall(r"IPv4[^:]*:\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", out)
        else:
            out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"],
                                 capture_output=True, text=True).stdout
            cands = re.findall(r"inet\s+([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", out)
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
    args = sys.argv[1:]
    if "--detect" in args:
        bus = detect_bus()
        print("bus =", bus)
        return 0 if bus else 1
    if "--set" in args:
        v = int(args[args.index("--set") + 1])
        BACKEND.write(v)
        print("OK %d" % v)
        return 0
    if "--lux" in args:
        lux = float(args[args.index("--lux") + 1])
        pct = lux_to_pct(lux)
        BACKEND.write(pct)
        print("lux %g → %d%%" % (lux, pct))
        return 0

    say("start: platform=%s monitor=%s brightness=%s"
        % (sys.platform, monitor_name(), BACKEND.read()))
    if already_running():
        say("skip: 8770 已有实例在运行，本次退出")
        return 0
    try:
        httpd = Server(("0.0.0.0", PORT), Handler)
    except OSError as e:
        say("bind %d failed: %s (可能已有一个实例在运行)" % (PORT, e))
        return 0
    say("listening: http://%s:%d" % (lan_ip(), PORT))
    httpd.serve_forever()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("stopped by user")
    except Exception:
        import traceback
        _log_line("FATAL\n" + traceback.format_exc())
        raise
