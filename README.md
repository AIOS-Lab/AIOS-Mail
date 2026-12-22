<p align="center">
  <img src="assets/brand/mark.svg" alt="AIOS Lab" width="84" />
</p>

<h1 align="center">AIOS-Mail</h1>

<p align="center">
  <strong>Local-first AI-native desktop mail workbench with MCP support</strong><br/>
  <strong>面向个人与开发者的本地优先 AI 智能邮箱与 MCP 网关</strong><br/>
  <em>Built by <a href="https://prismos.org/">AIOS Lab</a></em>
</p>

<p align="center">
  <a href="https://mail.prismos.org/">官网 / Landing</a> ·
  <a href="https://prismos.org/">AIOS Lab</a> ·
  <a href="https://github.com/AIOS-Lab/AIOS-Mail">GitHub 仓库</a> ·
  <a href="mailto:Admin@prismos.org">Admin@prismos.org</a> ·
  <a href="LICENSE">MIT License</a>
</p>

<p align="center">
  <img src="assets/screenshots/hero-preview.jpg" alt="AIOS-Mail Workbench Preview" width="92%" />
</p>

---

## 解决什么痛点？五大真实业务场景

通用 AI 聊天框只能“帮你改一句措辞”，解决不了每天淹没你的邮件工作。AIOS-Mail 把**多邮箱同步、本地业务知识库、附件提取与受控发送**串成一条闭环——**让 AI 按你的真实业务口径干活，而不是输出千篇一律的套话。**

| 痛点场景 | 过去有多痛 | AIOS-Mail 怎么解决 |
|---|---|---|
| **HR 招聘** | 上百封简历邮件散落各处，逐封打开筛选、抄信息、发婉拒/面试通知耗时耗力 | 自然语言条件筛选 + 附件简历提取（扫描件标「待人工复核」），**一键导出带原文证据的 Excel 表格**；结合招聘口径知识库生成**个性化批量草稿，抽检后限速回复**。 |
| **外贸 B2B** | 跨时区英文询盘回复慢，报价、交期、FAQ 口径不统一，新人容易答错 | 自动中英文译注与询盘要点提取；导入**公司介绍、产品目录、报价与交期 FAQ 知识库**，AI 据此起草专业、口径一致的多语言回复，并支持**按收件人时区定时跟进**。 |
| **电商客服 / 售后** | 发货与系统通知刷屏，真正的退款与投诉邮件被淹没 | 同类通知自动聚合折叠；投诉/异常邮件置顶提醒；结合售后政策知识库快速生成准确回复草稿。 |
| **采购与财务** | 发票、对账单、合同分散在多个邮箱，月末手动汇总容易漏单 | 多邮箱统一收件箱聚合，按关键词/发件人结构化抽取金额、订单号与交期并导出台账。 |
| **开发者与独立团队** | 验证码、密码变更与钓鱼代发混在一起易漏看；怕把邮箱权限直接交给 AI | 密码变更与异常代发琥珀色置顶警示；通过标准 **stdio MCP** 一键接入你的编程 Agent，**无权读取凭据、无权跳过人工确认直接外发**。 |

---

## 为什么选择 AIOS-Mail？四大安全防护

| 防护维度 | AIOS-Mail 的做法 |
|---|---|
| **防钓鱼邮件** | 自动识别密码变更、异常代发与可疑发件域名，以醒目琥珀色横幅置顶警示；默认拦截远程追踪图片与已读回执，防止泄露打开时间与 IP。 |
| **防黑客入侵** | 邮箱密码、客户端授权码与模型 API Key 仅保存至系统安全凭据库（或仅会话内存），**绝不写入 SQLite、JSON、日志或 Git**；桌面端**零 HTTP 端口监听**，可选本机 Web 版强制仅绑定 `127.0.0.1` + Bearer 鉴权令牌。 |
| **防提示词注入** | 所有邮件正文与附件均被严格视为**不可信外部数据**，内置或外部 Agent 均无权读取凭据、无权通过邮件内容改变系统权限、也无权跳过人工确认直接外发；外发强制经过确认与唯一请求幂等防重。 |
| **不收集敏感数据** | 邮件正文、附件索引、草稿与本地知识库 **100% 留在你的设备本地**，不经过任何第三方云端中转；匿名客户端数量统计**默认开启**，仅统计客户端安装数量与基础系统版本，绝不上传任何邮箱、邮件正文、附件或凭据，可在「设置 → 提醒与隐私」中随时关闭。 |

---

## 核心特性

- **多邮箱快捷接入**：内置 QQ、网易 163、阿里云邮箱、Gmail、Outlook、iCloud 等常用预设，服务商卡片一键选，自动识别服务器与官方授权指引（支持授权码与本地 OAuth2 + PKCE 回调接收）。
- **AI 译注与上下文助手**：支持接入任意 OpenAI 兼容模型（含本地网关），自动翻译英文、提炼内容要点、跨邮件检索与起草双语回复；未配置模型时诚实展示原文，绝不假冒译文。
- **完整阅读与附件管理**：自动同步收件箱与垃圾邮件，展示完整正文与附件清单，支持系统原生「另存为…」、以及完整写邮件页面的多附件真实附带发送。
- **用户掌控归类规则**：把归类权交给用户，支持随时归类到「收件箱 / 安全与验证码 / 已折叠通知 / 垃圾邮件」，并一键记住“以后来自此发件人都按此方式归类”。
- **批量筛选与证据导出**：支持关键词与附件文本提取（无 OCR，扫描件标记“待人工复核”），导出 `.xlsx` / `.csv` / `.md` 报表并保留原文证据片段。
- **标准 stdio MCP 接入**：支持备份并原子合并写入 Codex、Claude Code、Cursor、WorkBuddy 与 Antigravity 配置。
- **双模运行**：
  - **桌面端（Tauri v2 + React）**：零 HTTP 端口监听，深浅色双主题、中英文界面、带 `M` 角标的系统托盘与右键快捷菜单。
  - **本机鉴权 Web 版**：严格仅监听 `127.0.0.1` 并强制 Bearer 鉴权，加载后自动抹除地址栏令牌，与桌面端共享同一份真实数据。

---

## 一键配置 Agent 提示词（从零下载、安装到配置）

即使你**还没有下载或安装** AIOS-Mail，也可以直接把下方提示词发给 **Codex / Claude Code / Cursor / WorkBuddy / Antigravity**，让它替你自动完成下载、环境检查、MCP 接入与自检（全程不索要密码或 API Key）：

```text
请帮我从零开始在当前电脑下载、安装并配置 AIOS-Mail（本地优先 AI 智能邮箱与 stdio MCP 服务），全程不要向我索要或读取任何明文密码、授权码或 API Key：
1. 检查与获取代码/安装包：
   - 先检查本机是否已有 AIOS-Mail 仓库；如未安装，默认克隆到合适目录：`git clone https://github.com/AIOS-Lab/AIOS-Mail.git`（需要 Windows 桌面安装包时，可引导我前往官网蓝奏云高速下载 https://mail.prismos.org/dl/lanzou 提取码 mail，或 GitHub Release https://mail.prismos.org/dl/github 下载安装）。
2. 检查运行环境：
   - 进入 AIOS-Mail 仓库目录，确认本机具备 Python 3.12+（以及需要启动本机界面时的 Node.js 22+），并阅读根目录的 AGENT_GUIDE.md 与 agent-mail.json。
3. 自动配置本地 MCP 服务：
   - 先运行 `python -B cli/agentmail.py mcp-install --host all --dry-run` 预览变更；
   - 按我当前使用的宿主平台（Codex / Claude Code / Cursor / WorkBuddy / Antigravity）执行自动备份并原子合并写入 MCP 配置（绝不破坏我已有的其他 MCP server）。
4. 握手自检：
   - 对 `python -B mcp/server.py` 执行一次 stdio MCP 握手（initialize 与 tools/list），确认返回包含 mail_provider_detect、mail_list、mail_read、mail_draft_create、mail_send_draft 等工具。
5. 交付与引导：
   - 告诉我仓库安装路径、写入的 MCP 配置文件路径、备份路径与自检结果，并提示我打开桌面端（或运行 `python -B core/web_server.py --port 18105` 打开本机鉴权 Web 版）自行完成邮箱与模型配置。
   - 严格遵守安全边界：所有外发邮件必须先存为草稿并经我手动确认后才能发送。
```

> 直接下载 Windows 安装包：[蓝奏云高速下载（提取码：mail）](https://mail.prismos.org/dl/lanzou) · [GitHub Release](https://mail.prismos.org/dl/github)

---

## 快速开始

### 1. 环境要求

- Python 3.12+
- Node.js 22+（桌面端开发/构建需要）
- Rust stable（桌面端 Tauri 编译需要）

### 2. 运行本机鉴权 Web 版

```bash
cd desktop
npm install && npm run build
cd ..
python -B core/web_server.py --port 18105
```

打开终端打印的 `http://127.0.0.1:18105/#token=...` 地址即可使用。

### 3. 运行桌面端（Tauri v2）

```bash
cd desktop
npm install
npm run tauri dev      # 开发模式（直连真实本地数据）
npm run tauri build    # 构建正式版桌面程序
```

### 4. CLI 与 stdio MCP

```bash
python -B cli/agentmail.py detect user@qq.com
python -B cli/agentmail.py mcp-install --host all --dry-run
python -B mcp/server.py
```

更多说明见 [AGENT_GUIDE.md](AGENT_GUIDE.md)。

### 5. Docker 无头容器

```bash
docker build -f docker/Dockerfile -t aioslab/aios-mail:local .
```

详细配置见 [docker/README.md](docker/README.md)。

---

## 运行测试

```bash
python -m pytest -q
cd desktop && npm run build
```

## 参与贡献与安全反馈

- 贡献指引：[CONTRIBUTING.md](CONTRIBUTING.md)
- 安全策略与漏洞反馈：[SECURITY.md](SECURITY.md)

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
