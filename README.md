# 🩺 node-doctor · 节点医生

**测速是绿的，想上的站却打不开？让节点医生去那个站看一眼。**

节点医生定期检查代理出口的连通性。连续两次检查失败才按优先名单后台测速，切换前再确认原线路仍然不通。纯 Python 标准库，零第三方依赖。

- **手动检查网站**　勾选 ChatGPT、DMM GAMES 后点「检查当前出口」，分别查看访问结果。网站检查不会触发换线。
- **你说了算**：给常用节点排优先级，把不想用的放进黑名单。
- **不动系统代理**：通过 mihomo 兼容客户端的控制接口读取和切换节点，不修改代理客户端的配置文件。节点医生有自己的配置文件。
- **没事不烦你**：正常时安静运行；可单独开启 OpenAI 状态提醒，变化才写日志。

## Windows：先打开界面

需要 **Python 3.11 或更新版本**，以及支持 mihomo 控制接口的代理客户端（例如兼容的 Clash 客户端或 SakuraCat）。

1. 下载并解压本仓库，双击 [`node_doctor_gui.vbs`](node_doctor_gui.vbs) 打开节点医生；也可以运行 `python node_doctor_gui.py`。
2. 在默认的 **体检设置** 页勾选想测的网站、选择策略组，再点 **读取本组节点**。策略组就是代理客户端里一组可切换的线路。
3. 把常用节点放进 **优先使用**，把不想用的放进 **不使用**。点 **保存配置**，再启动医生；已经在运行的话，重启医生后生效。
4. 客户端接口或代理端口和示例不同时，去 **高级设置 · TOML** 修改。体检间隔和可选的 OpenAI 状态心跳在 **间隔与监测**。

界面是 XP 蓝色渐变、米灰面板和凸按钮。平时选网站、调节点，不用打开 TOML。

> 网站体检只检查公开入口，不能替代登录后实际使用。OpenAI 状态心跳只报告官方服务状态，也不能代替你这条线路的体检。

### 日服深度体检

在「日服深度体检」页读取线路。可以直接体检当前线路，或选一个节点临时试用，再体检试用线路。试用默认五分钟，支持立即切回。试用期间该策略组暂停自动换线，倒计时到期自动恢复原线路。期间手动另选线路会结束试用并保留手动选择。关闭窗口后，已开始的试用仍会尝试按时恢复原线路。

深度体检分别显示刀剑乱舞日服入口、启动 WASM 下载及游戏画面。只有手动深测才下载启动文件，校验完成后不保留文件。配合本机まあ丸开发版打开的日服浏览器，可优先使用游戏当前请求的 WASM，并判断当前画面是否在本丸；没有读到当前版本时会明确标注参考版本。可使用「重查游戏画面」单独刷新该结果。独立安装可设置 `MAAMARU_ROOT` 指向本机まあ丸源码目录。

## 命令行 / 高级配置

把 [`config.example.toml`](config.example.toml) 另存为 `config.toml`，填上客户端的控制地址、端口和策略组。已有配置的话，不用重新复制覆盖。

```bash
python node_doctor.py --once   # 运行一轮联网检查，可能自动换线
python node_doctor.py --sites-only  # 仅检查勾选的网站，不换线
python node_doctor.py          # 常驻守护
```

Windows 下也可以双击 `node_doctor.vbs` 隐藏命令行窗口运行。若想开机启动，可把快捷方式放进 `shell:startup`。

`config.example.toml` 里有逐行注释，常用字段：

- `[[controllers]]`：客户端内核的控制口 + 对应的本地代理口，可配多个候选，
  从上到下找第一个活的；
- `[[targets]]`：每个目标设置策略组、偏好名单、黑名单，以及自动检查用的 probe_url 和 expect。同组目标一起体检，候选按配置顺序试，任一黑名单命中便跳过；
- `sites`：可填 `["chatgpt", "dmm"]`。手动检查各网站入口是否返回 HTTP 200，结果只供参考。已有配置无需取消勾选；
- `openai_heartbeat`：查询 [OpenAI 官方状态](https://status.openai.com/)。网站体检检查公开入口，心跳报告官方整体服务状态。登录后的会话和游戏需通过应用本身验证；
- 节奏参数：体检间隔、全灭躺平时长、延迟上限。

配置里 `expect` 的妙用：有些 API 不带钥匙本来就该回 401/421——
把这设成期望值，「能连上但被拒」也算网络通，不会误判成死。

## 出身

它是从真实运维里长出来的：先后部署在三台环境迥异的机器上——

1. 家里笔记本（代理客户端大版本换代后换了控制口，改两行配置重新上岗）；
2. 公司工位机（无管理员权限环境，配合 SSH 隧道远程喂药）；
3. 一台云服务器（无人值守，给浏览器自动化兜底的常驻版）。

三个形态同一套逻辑：**出口死了才出手，平时不打扰。**

## English TL;DR

A tiny watchdog for mihomo-compatible proxy clients (Clash family).
It checks connectivity using the configured probe URL and expected status.
After two failures it tests alternatives in preference order and rechecks
the current route before switching. Optional site checks only report results. Zero dependencies, stdlib only,
Python 3.11+. Multiple targets with independent probe URLs, per-target
preference/blacklist, graceful backoff during fleet-wide outages.
The app changes node selection through the control API and leaves system proxy settings alone.
