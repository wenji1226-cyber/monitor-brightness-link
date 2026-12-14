#!/usr/bin/env sh
# 前台启动亮度服务（Linux / macOS 类环境）。
# 后台自启请用 systemd user unit，见 docs/LINUX.md。
set -e
cd "$(dirname "$0")/.."

if ! command -v python3 >/dev/null 2>&1; then
    echo "未找到 python3，请先安装 Python 3.9+" >&2
    exit 1
fi

if ! command -v ddcutil >/dev/null 2>&1; then
    echo "警告：未找到 ddcutil，DDC/CI 后端不可用。安装：sudo apt install ddcutil" >&2
fi

exec python3 server/brightness_server.py "$@"
