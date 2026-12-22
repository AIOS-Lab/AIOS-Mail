# AIOS-Mail · Docker 无头部署指南

适用于 Docker、Linux 服务器和容器化 Agent。容器提供 stdio MCP 和 CLI，不包含桌面 GUI。

## 构建镜像

```bash
docker build -f docker/Dockerfile -t aioslab/aios-mail:local .
```

## 作为 stdio MCP 接入

```json
{
  "mcpServers": {
    "agent-mail": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-v", "agent-mail-data:/data",
        "aioslab/aios-mail:local"
      ]
    }
  }
}
```

## 作为 CLI 使用

```bash
docker run --rm -i \
  -v agent-mail-data:/data \
  aioslab/aios-mail:local \
  python -B cli/agentmail.py detect user@qq.com
```

## 凭据和附件

容器默认以非 root 用户运行，数据卷为 `/data`。容器环境通常没有系统钥匙串，因此凭据只能通过运行时 Secret 或当前会话环境注入。禁止把密码、授权码、Refresh Token 或模型 API Key 写入 Dockerfile、compose 文件、镜像层或 Git。

附件目录使用只读挂载。

```bash
docker run --rm -i \
  -v agent-mail-data:/data \
  -v "$PWD/attachments:/attachments:ro" \
  aioslab/aios-mail:local
```

Docker 形态属于无头运行路径。桌面端的系统托盘、开机自启和 Windows Credential Manager 不在容器内提供。
