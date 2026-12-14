# Linux 侧部署（Pop!_OS / Ubuntu / Debian）

本项目在 Linux 上走 `ddcutil` 直接发 DDC/CI 命令，不依赖 `screen_brightness_control`。
`brightness_server.py` 会按 `sys.platform` 自动选择后端，无需改代码。

其他发行版把 `apt` 换成对应包管理器即可（`ddcutil` 在各主流发行版仓库里都有）。

## 1. 依赖

```bash
sudo apt install ddcutil python3
```

`ddcutil` 通过 `/dev/i2c-*` 与显示器通信，当前用户必须在 `i2c` 组：

```bash
sudo usermod -aG i2c "$USER"
```

**改完组必须重新登录**（或重启）才生效。`newgrp i2c` 只对当前终端有效，服务进程拿不到。

## 2. 先验证 DDC/CI 能读能写

这一步不通，后面都不要做：

```bash
ddcutil detect                 # 应列出 1 台显示器，并给出 I2C bus 号
ddcutil getvcp 10              # 读当前亮度（VCP 0x10）
ddcutil setvcp 10 40           # 写 40%
ddcutil getvcp 10              # 再读，应变成 40
```

常见失败：

| 现象 | 原因 |
|---|---|
| `Permission denied` / 提示需要 sudo | 用户不在 `i2c` 组，或改了组没重新登录 |
| `No displays found` | 显示器/VGA 转换器掐掉了 DDC 通道；换直连显卡的接口 |
| `getvcp` 读得到、`setvcp` 无效 | 该屏 VCP 0x10 只读或 OSD 假控制，本项目不适用 |

## 3. 运行

前台（Ctrl+C 退出）：

```bash
./server/start-server.sh
```

等价于：

```bash
python3 server/brightness_server.py
```

启动后会打印局域网地址与总线号：

```text
start: platform=linux monitor=... brightness=38
listening: http://192.168.1.23:8770
```

日志与配置不写在仓库目录，而是：

| 文件 | 路径 |
|---|---|
| 日志 | `~/.config/brightness_server/brightness_server.log` |
| 配置 | `~/.config/brightness_server/config.json` |

## 4. 开机自启（systemd user unit）

新建 `~/.config/systemd/user/brightness-server.service`，把 `WorkingDirectory` 与 `ExecStart` 里的路径换成你 clone 的实际位置：

```ini
[Unit]
Description=Ambient brightness link (DDC/CI over LAN)
After=graphical-session.target

[Service]
Type=simple
WorkingDirectory=%h/monitor-brightness-link
ExecStart=/usr/bin/python3 %h/monitor-brightness-link/server/brightness_server.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now brightness-server
systemctl --user status brightness-server        # 看是否 active (running)
journalctl --user -u brightness-server -n 30     # 看输出
```

说明：

- `WantedBy=default.target` 是**用户登录后**启动，日常桌面使用足够，不需要 `loginctl enable-linger`。
- 若希望不登录也运行（例如当软路由/无头机器），才需要 `sudo loginctl enable-linger "$USER"`。
- 脚本自带单实例探测：unit 与手动启动同时触发时，后启动的那个会打印 `skip: 8770 已有实例在运行，本次退出` 并退出，不会抢端口。

## 5. 防火墙

若启用了 `ufw`，需放行手机访问的端口：

```bash
sudo ufw allow from 192.168.0.0/16 to any port 8770 proto tcp
```

## 6. 两点实现细节

- **总线号是缓存来的**：`ddcutil detect` 单次要 0.8s 左右，页面每 2.5s 轮询不能每次都扫，因此总线号只在缓存缺失时才探测。若休眠唤醒后显示器总线号发生变化，重启服务即可（`systemctl --user restart brightness-server`）。
- **Linux 下的平滑过渡是近似的**：`ddcutil setvcp` 单次写入约 0.3–1.5s，`/api/fade` 用 4 步逼近，观感不如 Windows 细腻，属工具链限制。

排障见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。
