# node-doctor · 节点医生

代理出口死了，自动换活节点。零依赖，纯 Python 标准库，一百来行正经代码。

## 为什么造它

代理订阅的节点生死**按小时翻篇**：这一小时好好的，下一小时整片出口被掐。
而客户端自带的「自动选择」只看延迟——延迟绿油油，不代表你要上的那个站打得开
（有些站点按出口地区拉黑，延迟测试根本测不出来）。

于是每次断网都是同一套人工流程：发现死了 → 打开客户端 → 挨个点测速 →
换一个 → 不行再换。一天来几遍，烦不胜烦。

节点医生把这套流程自动化了，而且做得比客户端的自动选择**更懂你**：

- **用真实目标体检**——你要哪个站通，就测哪个站。延迟会骗人，目标站的
  状态码不会；
- **偏好名单 + 黑名单**——换节点按你的口味来，名不副实的节点永远不选；
- **多目标各自盯**——通用出口和「挑食」的特定应用可以分开体检、分开钉节点；
- **全灭就躺平**——节点成片死亡是有涨落的，扫不到活口就安静等回潮，
  不空转、不刷错误；
- **平时不打扰**——出口活着它一句话都不说；日志半 MB 封顶，自己砍头留尾。

它只做两件事：通过 mihomo 兼容控制口（Clash / SakuraCat 及各类套壳客户端
通用）测速、切节点。**不碰配置文件，不改系统代理。**

## 快速开始

需要 Python 3.11+（用了标准库 `tomllib`，没有任何第三方依赖）。

```bash
cp config.example.toml config.toml   # 改成你的控制口、策略组和节点名单
python node_doctor.py --once         # 先体检一轮看看通不通
python node_doctor.py                # 没问题就常驻守护
```

Windows 下双击 `node_doctor.vbs` 可以隐藏黑窗运行；想开机自启，把它的
快捷方式扔进 `shell:startup`（Win+R 输入 `shell:startup` 回车）。

## 配置

`config.example.toml` 里有逐行注释，核心就三块：

- `[[controllers]]`：客户端内核的控制口 + 对应的本地代理口，可配多个候选，
  从上到下找第一个活的；
- `[[targets]]`：一个体检目标 = 一个策略组 + 一个探测地址 + 期望状态码 +
  偏好/黑名单。多个 `[[targets]]` 各管各的；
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
Read-only on the control API: never touches config files or system proxy.
