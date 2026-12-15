# 亮度联动 · Ambient Brightness Link

用一部安卓手机当环境光传感器，按工效学文献的曲线换算**目标亮度（nits）**，再通过 DDC/CI 直接调整显示器背光。

面向的场景：**外接显示器没有环境光传感器**，而 Windows 本身不给外接屏提供亮度滑块，系统自带的"自适应亮度"也管不到它们（那是给笔记本内置屏用的）。

> English: Drive an external monitor's backlight from an Android phone's ambient light sensor. Unlike naive "lux → brightness percentage" mappings, this project converts illuminance to a **target luminance in nits** based on ISO 9241-303 and published visual-comfort studies, then inverts the panel's response curve to get the DDC/CI percentage.

---

## 为什么做这个

现成方案都有明显门槛：

| 方案 | 问题 |
|---|---|
| Twinkle Tray 等 PC 端工具 | 支持 DDC/CI 调光，但环境光只认 Windows HID 传感器或 Yocto-Light-V2 商用探头 |
| DeskBrightness | 思路一致，但依赖 ADB + 开发者选项，手机重启后无线调试常掉配对 |
| 显示器自带"智能亮度" | 入门型号基本没有；有也常常和软件控制打架 |

这个项目的取舍：**免 ADB、免 root、免装第三方桌面端**，PC 侧只有一个 Python 文件（Windows 两个批处理，Linux 一个 shell 脚本）。

## 平台支持

同一份 `brightness_server.py`，按 `sys.platform` 选择后端：

| 平台 | 后端 | 说明 |
|---|---|---|
| Windows 10/11 | `screen_brightness_control` → DDC/CI (VCP 0x10) | 主力环境；日志写在脚本同目录 |
| Linux 桌面（Pop!_OS / Ubuntu 等） | `ddcutil` → DDC/CI | 需系统包 `ddcutil` 且当前用户在 `i2c` 组；日志写在 `~/.config/brightness_server/` |

Linux 侧的依赖、权限与 systemd 自启见 [docs/LINUX.md](docs/LINUX.md)。

## 架构

```
[安卓手机]                       [Windows / Linux PC]
TYPE_LIGHT 光感                  brightness_server.py  (端口 8770)
   │  lux                             │
   ├─ EMA 低通滤波                    ├─ GET /set?v=NN  ──► sbc(Windows) / ddcutil(Linux)
   ├─ lux → 目标 nits（文献曲线）      │                        │
   ├─ nits → 面板百分比（幂律反解）     ├─ GET /api/state          ▼
   └─ HTTP over LAN ──────────────►  └─ GET /app.apk       DDC/CI (VCP 0x10)
                                                              显示器背光
```

两段式换算是本项目与同类工具最主要的不同：

1. **环境照度 → 目标亮度**：对数插值，锚点来自 ISO 9241-303 与多项主观舒适度实验；
2. **目标亮度 → 显示器百分比**：`pct = 100 × (nits / maxNits)^(1/γ)`，因为背光百分比与输出亮度是幂律关系而非线性。

详见 [docs/CURVE.md](docs/CURVE.md)。

## 界面

<p align="center">
  <img src="docs/app-screenshot.jpg" width="300" alt="安卓端界面：环境 21 lux，目标 36 nits，建议 26%">
</p>

手机端只做三件事：读环境照度、按文献曲线算出**目标亮度（nits）**、换算成显示器的百分比。手动模式点「立即应用」，自动模式持续推送（差值 ≥2%、间隔 ≥1.2s）。

<p align="center">
  <img src="docs/twinkle-tray-coexist.png" width="620" alt="Twinkle Tray 设置：关闭启动时调整亮度">
</p>

推荐与 [Twinkle Tray](https://github.com/xanderfrangos/twinkle-tray) 共存：让它只负责手动微调（托盘滑块、快捷键），**关掉它的「启动时调整亮度」**，把自动调节完全交给本项目。两者写的是同一个 DDC/CI 寄存器（VCP 0x10），不会损坏硬件，但同时做自动调节会互相顶掉对方的设置。

## 快速开始

### 1. PC 端

#### Windows 10/11

```powershell
pip install screen_brightness_control
python server/brightness_server.py
```

首次运行会打印局域网地址，例如 `http://192.168.1.23:8770`。
首次被手机访问时，Windows 会弹防火墙提示，勾选**专用网络**并允许。

正常启动的输出是这样（`start:` 那行会顺便报出显示器名和当前亮度，可以用来确认 DDC/CI 通道通不通）：

```text
start: monitor=Philips Generic Monitor brightness=28
listening: http://192.168.3.3:8770
```

如果已经有实例在跑，第二次启动只会打印 `skip: 8770 已有实例在运行，本次退出` 然后退出——这是防止两个进程抢同一个端口的保护（Windows 的 `SO_REUSEADDR` 默认允许重复绑定，连接会随机落到其中之一，表现就是"有时能连有时不能"）。

确认显示器支持 DDC/CI 写入：

```powershell
python -m screen_brightness_control -l      # 应能看到你的显示器
python -m screen_brightness_control -d 0 -s 40
```

> 注意：这个库里方法名是 `vcp`（不是 `ddc`）；部分 Python 版本不会生成 `sbc.exe`，用 `python -m` 调用更稳。

#### Linux（Pop!_OS / Ubuntu 等）

```bash
sudo apt install ddcutil
sudo usermod -aG i2c "$USER"        # 加入 i2c 组后需重新登录
ddcutil detect                      # 应列出显示器与 I2C bus 号
./server/start-server.sh            # 等价于 python3 server/brightness_server.py
```

启动输出里会带平台与总线号，可据此确认后端探测成功：

```text
start: platform=linux monitor=... brightness=...
listening: http://192.168.1.23:8770
```

若 `ddcutil detect` 报权限错误，说明 `i2c` 组未生效（需注销重登）。完整说明见 [docs/LINUX.md](docs/LINUX.md)。

### 2. 安卓端

APK 未随仓库提供（仅发布源码）。自行构建步骤见 [docs/BUILD.md](docs/BUILD.md)，**无需 Gradle / Android Studio**，只用 `aapt2 + javac + d8 + apksigner`。

安装后打开 App，它会先试上次成功的地址，连不上则自动扫描本网段寻找 8770 端口。

### 3. 界面说明

- 大字：当前建议的显示器亮度百分比
- 下方：`目标 XX nits`，可直接与文献区间对照
- **自动同步到电脑** 开关：开启后连续推送（差值 ≥2% 且间隔 ≥1.2s 才发，避免高频写 DDC 让显示器 OSD 卡顿）
- **查找电脑**：手动重新扫描
- **设置**：电脑地址、面板最高亮度（nits）、亮度曲线指数、最低亮度

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 手机网页遥控（拖动条 + 预设） |
| GET | `/set?v=40` | 设置亮度 0–100，返回 `OK 40` |
| GET | `/api/set?v=40` | 同上 |
| GET | `/api/fade?v=40` | 平滑过渡 |
| GET | `/api/state` | `{"brightness":40,"monitor":"...","error":""}` |
| GET | `/lux?e=18` | PC 端按文献曲线算 `lux → nits → %`，返回 `{"lux":18,"pct":25,"nits":33.9}` |
| GET | `/state` | 诊断：`{"platform":"win32","port":8770,"bus":null,"last_pct":40,"uptime_s":...}` |
| GET | `/app.apk` | 下载同目录下最新 APK |
| GET | `/app-version` | `{"build":"1.2","bytes":29075}` |

`/set` 这个接口对任何自动化工具都友好，例如 Tasker / MacroDroid 里一条 HTTP 请求即可接入。

## 已知限制

- **无鉴权**：服务监听 `0.0.0.0`，同一局域网内任何人都能调你的屏幕亮度。**只应在可信局域网使用**。
- **HDR 模式下 DDC/CI 亮度多数失效**，属协议与驱动限制，非本项目问题。
- **扩展坞 / KVM / 转接头 / VGA** 常会掐掉 DDC 通道，直连显卡最可靠。
- **显示器 0% 仍有余亮**，本项目只调背光，不做软件蒙版压暗。
- **手机光感会被屏幕自身的光污染**：手机正对屏幕时读数偏高，会形成"屏幕变亮 → 读数变高 → 再变亮"的正反馈。请把手机放在屏幕侧面或背对屏幕。
- **百分比不等于亮度**：不同显示器同一百分比的实际 nits 可能差 3–5 倍，`maxNits` 应按面板规格填写。
- **显示器休眠唤醒会回到硬件默认亮度**（本机为 26%）：硬件行为，与软件无关。服务端收到过 `/set` 后会每 5 秒核对硬件并自动拉回目标值（日志出现 `drift: ... -> rewrite`）；运行期间手动用 Twinkle Tray / 显示器按键调亮度会在 ≤5 秒内被拉回目标值。详见 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) 第 6 节。
- **自启未随仓库提供**：各人环境不同。Windows 用 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 指向 `pythonw.exe`（无控制台窗口）；Linux 用 systemd user unit。两种做法、以及"配好了但开机没起来"的排查顺序，见 [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)。
- **双系统（Windows + Linux）会让系统时间差一个时区**：Linux 默认把硬件时钟存 UTC，Windows 默认按本地时间读，表现为开机后时间偏 8 小时、约几分钟后被 NTP 拉回，期间写出的日志时间戳不可信。修法同上文档。

## 参考

- ISO 9241-303:2011 §5.2.3（500 lx 办公场景推荐 100–150 cd/m²）、§5.2.4（亮度平衡与眩光）
- Zhou Y. et al., *Applied Sciences* 2021, 11(9):4108 — 晚间不同照度下的最优屏幕亮度
- EN 12464-1:2021（办公 500 lx / UGR ≤ 19）、GB 50034-2013、JGJ 16-2008 §10.2.10（亮度比 ≤3:1 / ≤10:1）
- GB/T 43978-2024 表 2（照度分档对应屏亮度）

## License

MIT —— 见 [LICENSE](LICENSE)。
