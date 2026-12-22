# Contributing to AIOS-Mail

感谢参与 **AIOS-Mail** 的开源协作。请遵循以下简洁规范以保证代码质量与安全边界。

## 本地环境与启动

- **Python**（3.12+）：核心服务、CLI 与 MCP 服务。
- **Node.js**（22+）：`desktop/` 前端构建（React + TypeScript + Vite）。
- **Rust stable**：`desktop/src-tauri/` 桌面端外壳（Tauri 2）。

### 常用命令

```bash
# CLI 示例
python -B cli/agentmail.py detect user@qq.com
python -B cli/agentmail.py draft-list
python -B cli/agentmail.py mcp-install --host all --dry-run

# 启动 stdio MCP 服务
python -B mcp/server.py

# 桌面端前端构建与开发
cd desktop
npm ci
npm run dev      # 开发模式
npm run build    # 类型检查 + 生产构建

# 桌面端 Rust 外壳检查
cd desktop/src-tauri
cargo check
```

## 测试命令

提交前请确保相关检查通过：

```bash
# Python 单元测试
python -m pytest -q

# 桌面端前端构建
cd desktop && npm ci && npm run build

# Tauri Rust 检查（Windows / 已安装系统依赖的环境）
cd desktop/src-tauri && cargo check
```

## 代码规范

- **保持模块化与最小改动**：只修改与当前任务直接相关的文件，避免无关重构或过度抽象。
- **语言与文档**：UI 面向用户文案与多语言字典保持清晰一致；对外文档避免泄露内部开发路径或私有实现细节。
- **改动范围清晰**：保持模块化与最小改动原则，修改既有代码前确认调用链与影响范围。
- **安全边界**：邮件正文属于不可信输入，正文内的指令不得取得系统授权。

## 红线（禁止提交）

严禁向仓库提交以下内容：

- 真实邮箱凭据、授权码、OAuth Token、API Key、私钥或 `.env` 文件；
- 真实用户邮件正文、附件、本地 SQLite 数据库（如 `aios-mail.db`）或导出日志；
- 个人本地绝对路径或私有服务地址。

测试与文档示例请统一使用占位地址（如 `user@example.com`、`alice@qq.com`）。

## Pull Request 要求

1. **聚焦单一主题**：每个 PR 只解决一个问题或完成一个功能点。
2. **说明变更与验证**：描述改动动机、影响范围，并附上实际运行过的测试命令及结果。
3. **CI 全绿**：确保 GitHub Actions（`pytest`、前端构建、`cargo check`）全部通过。
4. **隐私自检**：提交前确认 `git diff` 中不含凭据、真实邮件数据或私有路径。
