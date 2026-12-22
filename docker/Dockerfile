FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    AGENT_MAIL_HOME=/data

COPY config/ ./config/
COPY prompts/ ./prompts/
COPY core/ ./core/
COPY cli/ ./cli/
COPY mcp/ ./mcp/
COPY agent-mail.json AGENT_GUIDE.md README.md ./

RUN useradd -m -u 1000 agentmail && mkdir -p /data/state && chown -R agentmail:agentmail /data /app
USER agentmail
VOLUME ["/data"]

# 默认以无头 stdio MCP 模式运行（也可通过 docker run --rm -i agentmail python -B cli/agentmail.py ... 调用 CLI）
ENTRYPOINT ["python", "-B", "mcp/server.py"]
