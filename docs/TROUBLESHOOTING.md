# 排障

按"症状"查，每条都给出可验证的判断依据，而不是猜测。

---

## 1. 开机后手机显示"电脑服务端没有连接"

**先判断是"服务没起来"还是"起来了连不上"**：看日志里有没有开机时间附近的 `start:` 行。

- 有 `start:` 但没有 `listening:` → 起来了但绑定失败，见第 4 条
- 连 `start:` 都没有 → **服务根本没被拉起**，继续往下
- 有 `listening:` 且手机仍连不上 → 跳到第 2 条

### 1.1 Windows：自启项四步排查

按顺序查，**这四步的顺序不能乱**，因为它们回答的是不同问题：

| 顺序 | 位置 | 回答的问题 |
|---|---|---|
| 1 | `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` | 有没有登记 |
| 2 | `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup` | 有没有放快捷方式 |
| 3 | `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run` | 是"被禁用"还是"被删除" |
| 4 | 任务计划程序（搜 `python` / 端口号） | 有没有别的机制 |

**第 3 步是关键区分点**：

- 键里**有**该条目、值为 `03 00 00 00 ...` → **被禁用**，重新启用即可
- 键里**没有**该条目 → 说明是**被删除**（或被清理工具移除），必须重建

两者修法不同，别混。注册表里"没有"并不等于"没配过"——配过也可能被第三方工具静默删掉，且不留禁用痕迹。

重建（无控制台窗口，`pythonw.exe`）：

```bat
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v BrightnessServer /t REG_SZ /d "\"%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe\" \"D:\path\to\brightness_server.py\"" /f
```

改完记得在安全软件（如 360 的"优化加速 → 启动项"）里把它设为**保持启用**，否则可能被周期性清理。

### 1.2 不要被"崩溃"误导

`main()` 里 `say()` 的日志在显示器读取之后才落盘，而 `read_v()` / `monitor_name()` 内部已有 try/except；顶层还有 `except Exception` 写 `FATAL`。

所以判断标准很简单：**日志里既无 `start:` 也无 `FATAL` → 进程没启动过；有 `FATAL` 才是崩溃**。

### 1.3 Linux

```bash
systemctl --user status brightness-server
journalctl --user -u brightness-server -n 50
```

`inactive (dead)` 且无输出 → unit 没被 enable，或 ExecStart 路径写错。

---

## 2. 服务在跑，但手机连不上

| 检查 | 说明 |
|---|---|
| 手机填的 IP 对不对 | 服务启动日志里的 `listening: http://x.x.x.x:8770` 才是可用地址 |
| 是不是代理网卡 | 若机器开了 TUN/代理，`UDP connect 8.8.8.8` 类探测常拿到 `10.x.x.x`。本项目专门解析 `ipconfig` 优先取 `192.168.*`，但仍建议对照日志确认 |
| Windows 防火墙 | 首次访问会弹提示，必须勾**专用网络**并允许；漏点会一直被挡 |
| Linux 防火墙 | `sudo ufw allow from 192.168.0.0/16 to any port 8770 proto tcp` |
| HDR 打开 | HDR 模式下多数显示器的 DDC/CI 亮度写入失效，与网络无关 |
| 扩展坞 / KVM / 转接 | 常掐掉 DDC 通道，改直连显卡接口试 |

用 PC 自己验证服务是否正常（排除网络因素）：

```bash
curl http://127.0.0.1:8770/api/state
curl http://127.0.0.1:8770/state     # 诊断，含 platform / bus / uptime_s
```

---

## 3. 双系统（Windows + Linux）系统时间差 8 小时

### 症状

每次进 Windows 后系统时间慢 8 小时，约几分钟后被 NTP 拉回；这期间写出的日志和文件时间戳全部偏移。

### 根因

Linux 默认把**硬件时钟（RTC）存 UTC**；Windows 默认把 RTC 当**本地时间**读。
两边语义不一致，差值恒等于时区偏移（中国 +8 小时）。

### 验证

事件查看器 → Windows 日志 → 系统，筛选来源 `Microsoft-Windows-Kernel-General`、事件 ID `1`，会看到类似：

```text
系统时间已从 2026-12-14T00:36:01Z 更改为 2026-12-14T08:36:02Z
```

一次跳变正好是 +8 小时，就是这个问题。

### 修法（二选一）

**A. 让 Windows 按 UTC 解释 RTC（推荐，与 Linux 默认一致）**

管理员命令提示符：

```bat
reg add "HKLM\SYSTEM\CurrentControlSet\Control\TimeZoneInformation" /v RealTimeIsUniversal /t REG_DWORD /d 1 /f
```

并确认快速启动关闭（开启时该标志在休眠恢复路径上可能不生效）：

```bat
reg add "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Power" /v HiberbootEnabled /t REG_DWORD /d 0 /f
```

**B. 让 Linux 把 RTC 当本地时间**

```bash
sudo timedatectl set-local-rtc 1 --adjust-system-clock
```

简单，但偏离 Linux 的 UTC 惯例，换发行版容易再踩。

### 注意：改完不会立刻正常

`RealTimeIsUniversal` 只改变**怎么解释**硬件时钟，不改变**RTC 里存的是什么**。
若 RTC 里仍是本地时间，下次开机还会错一次（随后被 NTP 拉回），再下一次才稳定。

想跳过过渡期：

```bash
# 在 Linux 里立即把 RTC 写成 UTC
sudo hwclock --systohc --utc
```

或让 Windows 保持运行到一次 NTP 同步之后再正常关机（关机时会按 UTC 写回 RTC）。

### 为什么值得修

时间不对会**污染整条排查证据链**：把 16:34 的启动记录读成 08:34，就会误判成"夜里关机后就没再起来过"，排查方向整体跑偏。

---

## 4. 两个实例抢同一个端口，表现为"有时能连有时不能"

Windows 的 `SO_REUSEADDR` 允许重复绑定同一端口，两个进程会同时"监听成功"，连接随机落到其中之一。

本项目在启动时先探测 `127.0.0.1:8770`，已有实例就打印：

```text
skip: 8770 已有实例在运行，本次退出
```

看到这行是**正常保护**，不是故障。若确实要重启服务，先结束旧进程：

```bat
taskkill /F /PID <旧进程PID>
```

```bash
systemctl --user restart brightness-server
```

---

## 5. Linux 下 `ddcutil` 报权限错误

```bash
sudo usermod -aG i2c "$USER"
```

改完**必须重新登录**。`newgrp` 只对当前 shell 生效，systemd 服务进程拿不到新组。

详细依赖与安装顺序见 [LINUX.md](LINUX.md)。

---

## 6. 显示器休眠唤醒后亮度自己变回默认值，手机设回去却"没反应"

### 症状

手机已把亮度设为 19%，过一段时间（或屏幕休眠再唤醒后）显示器自己变成 26%；此时手机再发 `/set?v=19`，日志只有 `GET /set?v=19 ... 200`，**没有** `set 19%  ok`，屏幕仍停在 26%。全程没有任何 `/set` 请求，服务也没有重启。

### 根因

1. 显示器休眠唤醒 / 重新上电后会恢复硬件默认亮度（本机 27B2N3500G 为 26%），与软件无关——每次启动日志的 `start:` 行读到的都是 26；Linux 下 `ddcutil getvcp 10` 也可独立复核。
2. 旧版服务端用内存里的"上次写入值"去重：`if v == self._last_val: 跳过`。硬件被显示器自己改回 26 后，内存仍记为 19，于是 `/set?v=19` 被当作重复请求吞掉，还回 `200 OK 19`。

### 修法（已内置）

- **去重前先核对硬件**：请求值等于缓存时，先 `read()` 读真实亮度；只有硬件确实等于目标值才跳过，否则照常写入。
- **漂移守护**：记住最近一次 `/set` 的目标值，空闲时每 5 秒读一次硬件；实际值 ≠ 目标值就自动重写，日志留痕：

```text
drift: hw=26 target=19 -> rewrite
set 19%  ok (drift)
```

### 注意

- 漂移守护只在收到过一次 `/set` 后生效；服务重启后尚未收到指令时不会主动改屏。
- 手机 App 端无需任何改动，接口与返回格式不变。
- 服务运行期间用 Twinkle Tray / 显示器按键手动改亮度，会在 ≤5 秒内被拉回目标值；要手动调，先从手机改目标值或停掉服务。
