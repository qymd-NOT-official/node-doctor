# 🩺 node-doctor · 节点医生

**测速是绿的，想上的站却打不开？让节点医生去那个站看一眼。**

节点医生用你关心的网站给代理线路做体检。当前线路不通时，按你的优先名单找一条能用的；都不通，就等一会儿再查，不来回乱切。纯 Python 标准库，零第三方依赖。

- **按网站体检**：可选 ChatGPT、DMM GAMES。同一组线路要通过这组配置的全部体检才会被选中。
- **你说了算**：给常用节点排优先级，把不想用的放进黑名单。
- **不动系统代理**：通过 mihomo 兼容客户端的控制接口读取和切换节点，不修改代理客户端的配置文件。节点医生有自己的配置文件。
- **没事不烦你**：正常时安静运行；可单独开启 OpenAI 状态提醒，变化才写日志。

## Windows：先打开界面

需要 **Python 3.11 或更新版本**，以及支持 mihomo 控制接口的代理客户端（例如兼容的 Clash 客户端或 SakuraCat）。

1. 下载并解压本仓库，双击 [`node_doctor_gui.vbs`](node_doctor_gui.vbs) 打开节点医生；也可以运行 `python node_doctor_gui.py`。
2. 在 **快速设置** 核对客户端的控制地址和本地代理端口。控制地址用来查线路和切线；代理端口用来访问网站做体检。
3. 在 **节点名单和网站** 选目标和网站、读取客户端节点，再按需要编辑优先名单和黑名单。一个「策略组」就是客户端里一组可以切换的线路。
4. 点 **保存配置**，再启动医生。医生已在运行的话，保存后重启医生才生效。

> 网站体检只检查公开入口，不能替代登录后实际使用。OpenAI 状态心跳只报告官方服务状态，也不能代替你这条线路的体检。

### 界面预告：XP 复古版

蓝色渐变、米灰面板、凸起来的按钮。候选版把「测哪些网站 → 用哪组线路 → 哪些节点优先或不使用」放进默认页，TOML 留在高级设置。**这版尚未合并到主分支**；上面的操作步骤说的是当前版本。

### 日服深度体检

在「日服深度体检」页读取线路。可以直接体检当前线路，或选一个节点临时试用，再体检试用线路。试用默认五分钟，支持立即切回。试用期间该策略组暂停自动换线，倒计时到期自动恢复原线路。期间手动另选线路会结束试用并保留手动选择。关闭窗口后，已开始的试用仍会尝试按时恢复原线路。

深度体检分别显示刀剑乱舞日服入口、启动 WASM 下载及游戏画面。只有手动深测才下载启动文件，校验完成后不保留文件。配合本机まあ丸开发版打开的日服浏览器，可优先使用游戏当前请求的 WASM，并判断当前画面是否在本丸；没有读到当前版本时会明确标注参考版本。可使用「重查游戏画面」单独刷新该结果。独立安装可设置 `MAAMARU_ROOT` 指向本机まあ丸源码目录。

## 命令行 / 高级配置

把 [`config.example.toml`](config.example.toml) 另存为 `config.toml`，填上客户端的控制地址、端口和策略组。已有配置的话，不用重新复制覆盖。

```bash
python node_doctor.py --once   # 运行一轮体检
python node_doctor.py          # 常驻守护
```

Windows 下也可以双击 `node_doctor.vbs` 隐藏命令行窗口运行。若想开机启动，可把快捷方式放进 `shell:startup`。

`config.example.toml` 里有逐行注释，常用字段：

- `[[controllers]]`：客户端内核的控制口 + 对应的本地代理口，可配多个候选，
  从上到下找第一个活的；
- `[[targets]]`：每个目标设置策略组、偏好名单、黑名单，以及网站预设或自定义探测地址。同组目标一起体检，候选按配置顺序试，任一黑名单命中便跳过；
- `sites`：可填 `["chatgpt", "dmm"]`。勾选的网站都须返回 HTTP 200，空名单沿用 `probe_url` 和 `expect`；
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
It health-checks your proxy exit against the *real sites you care about*
(not just latency), and when the exit dies, it walks your preference list
and pins the first node that actually works. Zero dependencies, stdlib only,
Python 3.11+. Multiple targets with independent probe URLs, per-target
preference/blacklist, graceful backoff during fleet-wide outages.
The app changes node selection through the control API and leaves system proxy settings alone.
