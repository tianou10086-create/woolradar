<div align="center">

# 📡 AI WoolRadar (`woolradar`)

**Zero-Dependency AI Free-Tier, Developer Credits & Outage Alert Radar**  
**零第三方依赖的 AI 大模型免费额度、开发者补贴、超低折福利与「拉闸避坑」全自动情报雷达**

[![CI](https://github.com/tianou10086-create/woolradar/actions/workflows/ci.yml/badge.svg)](https://github.com/tianou10086-create/woolradar/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(Pure%20Stdlib)-success)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[**English**](#-why-woolradar) · [**中文说明**](#-为什么做-ai-woolradar) · [**30秒快速启动**](#-快速开始-30-秒跑通) · [**零服务器云端托管**](#-零服务器-247-云端托管-github-actions)

</div>

---

## 💡 为什么做 AI WoolRadar？

跟踪 **Gemini / Google One**、**OpenAI / GPT**、**Claude / Anthropic** 生态的开发者福利、公益免费 API 网关与长期试用活动时，往往有两个痛点：
1. **噪音太多**：普通 8 折 / 75 折营销券、刷号灰产或开发模板混杂其中，人工刷 GitHub 费时费力；
2. **容易白折腾踩坑**：很多热门福利刚出两小时就风控“拉闸”（Issues 里全是 `Unable to Complete Purchase` / `交易未完成`），不知道失效还在照着教程折腾。

**AI WoolRadar** 仅使用 **100% Python 标准库（`pip install` 零依赖）**，自动完成多源盯盘、强度打分、Issues 风控拉闸预警，并直推到 **企业微信智能机器人（WebSocket 长连接/短连接）、微信（PushPlus / Server酱 / WxPusher）、iPhone Bark、Telegram、飞书、钉钉、Discord 与 Windows 原生通知**。

```mermaid
flowchart LR
    A["GitHub Watchlist + Authors + Search API<br/>(ETag 304 零配额损耗缓存)"] --> B["硬核福利评分引擎 (0-100)<br/>拦截普通折扣与灰产词"]
    A --> C["Issues & Release 健康度扫描<br/>自动识别拉闸/风控失效"]
    B --> D{"Score ≥ 75?"}
    C --> E{"触发风控预警?"}
    D -- Yes --> F["多通道即时派发 & SQLite 去重"]
    E -- Yes --> F
    F --> G["企微智能机器人 WS / 微信 / Bark / TG / Web 控制台"]
```

---

## ✨ 核心特性

- 🎯 **硬核福利评分引擎（拒收三瓜两枣）**：内置 0–100 评分模型（默认推送阈值 `75` 分），精准识别长周期 \$0 免费额度、开发者 Grant、高星免费 LLM API 聚合项目与 1 折级重磅活动；自动过滤 `75折 / 5% off` 等普通折扣，甚至当某项目新 Release 通告“免费失效退回普通折扣”时自动拦截误报喜报。
- 🚨 **独创「拉闸 / 失效避坑预警」**：实时扫描盯盘项目最新 Open Issues 与 Release 正文，一旦社区集中反馈风控或失效，立即推送 `🚨 避坑/拉闸预警`，省下白折腾时间。
- 🪶 **100% 纯 Python 标准库（零依赖）**：无需安装任何第三方包，内置轻量 Web 控制台（深色响应式 UI，支持手机局域网访问）、SQLite WAL 存储、RFC 6455 TLS WebSocket 客户端与 Windows 系统托盘。
- 💬 **原生支持企业微信智能机器人 API 长连接 & 云端短连接**：
  - 常驻模式下保持 `wss://openws.work.weixin.qq.com` 长连接，支持群内 `@机器人 最新 / 扫描` 实时互动问答；
  - Serverless / GitHub Actions 模式下自动切换一次性短连接鉴权直推，无需公网服务器或固定 IP。
- ☁️ **零服务器 24/7 免费托管**：内置 GitHub Actions 定时巡检模板，电脑关机也能每 30 分钟全自动盯盘推送。

---

## 🚀 快速开始（30 秒跑通）

无需 `pip install`，只要本机有 **Python 3.10+** 即可直接运行：

```bash
git clone https://github.com/tianou10086-create/woolradar.git
cd woolradar

# 启动本地 Web 控制台 (默认 http://127.0.0.1:18666)
python main.py

# 同一 Wi-Fi 允许手机浏览器访问看板 + 不自动弹窗
python main.py --lan --no-browser

# 仅执行单次全网扫描并输出 JSON 结果（适合 Crontab / CI）
python main.py --scan-once
```

Windows 用户也可以直接双击：
- `start_radar.bat`：启动控制台并开启局域网访问；
- `start_silent_tray.vbs`：无黑框静默后台运行并驻留右下角托盘图标。

---

## ☁️ 零服务器 24/7 云端托管（GitHub Actions）

不想开电脑？3 步实现永久免费 24 小时云端盯盘：

1. 将本仓库导入或 Fork 为你自己的 **Private（私有）仓库**（推荐私有以保护你的扫描状态快照）。
2. 在仓库 `Settings → Secrets and variables → Actions` 按需添加推送通道密钥（任选其一即可）：

| Secret 名称 | 说明 |
| :--- | :--- |
| `WOOLRADAR_WECOM_BOT_ID` | 企业微信智能机器人 `Bot ID`（API 长连接模式） |
| `WOOLRADAR_WECOM_BOT_SECRET` | 企业微信智能机器人 `Secret` |
| `WOOLRADAR_WECOM_GROUP_CHATID` | 企业微信目标群聊 `chatid`（首次可在本地绑一次自动获取） |
| `WOOLRADAR_PUSHPLUS_TOKEN` | 个人微信直推 PushPlus Token |
| `WOOLRADAR_BARK_URL` | iPhone Bark 推送地址（如 `https://api.day.app/你的Key`） |
| `WOOLRADAR_TG_TOKEN` / `WOOLRADAR_TG_CHAT_ID` | Telegram Bot Token 与 Chat ID |

3. 打开 [`.github/workflows/wool-radar-cron.yml`](.github/workflows/wool-radar-cron.yml)，取消 `schedule` 两行注释并提交，即可每 30 分钟在云端自动巡检并直推手机！

---

## 🧪 运行测试

```bash
python -m unittest discover -s tests -v
```

---

## 🌍 Why WoolRadar? (English Overview)

**AI WoolRadar** is a lightweight, **zero-dependency** intelligence monitor built entirely with the Python standard library. It tracks high-value AI developer credits, long-term free tiers, open-source free LLM API hubs (across Gemini, OpenAI, and Claude ecosystems), and **detects community-reported outages in real time** by analyzing GitHub Releases and Open Issues.

- **Signal over Noise**: Built-in scoring engine (`0–100`) filters out trivial `5%–25%` coupons and compliance-blocked spam.
- **Outage & Trap Warnings**: Alerts you immediately when watched tools break or hit rate/billing blocks.
- **Run Anywhere**: Desktop Web UI + Windows Tray, Android Termux, Docker/VPS, or 100% serverless on **GitHub Actions**.

---

## 🔗 相关项目与作者链接 (Related Projects)

- 📦 **[wecom-aibot-ws](https://github.com/tianou10086-create/wecom-aibot-ws)** — 从本项目提炼的独立开源库：**零依赖纯标准库 Python 企业微信智能机器人 WebSocket 长连接 / 短连接 SDK**。
- 🖥️ **[TBOX 桌面提词与实时语音助手](https://tboxapp.top)** — Windows 桌面级实时会议/演讲语音辅助与提词工具。

如果这个项目帮到了你，欢迎点一颗 **⭐ Star** 支持！欢迎提交 Issue 或 PR 补充优质盯盘源。
