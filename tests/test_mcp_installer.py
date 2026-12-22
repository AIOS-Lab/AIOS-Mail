"""core/mcp_installer.py 单元测试（全部使用 TemporaryDirectory 隔离）。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from core import mcp_installer


def test_list_targets_contains_all_expected_platforms():
    names = {item["name"] for item in mcp_installer.list_targets()}
    assert names == {"codex", "claude_code", "cursor", "workbuddy", "antigravity"}


def test_install_json_merge_backup_and_idempotent():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "mcp.json"
        original = {
            "mcpServers": {
                "other-server": {"command": "node", "args": ["other.js"]},
            }
        }
        cfg.write_text(json.dumps(original, indent=2), encoding="utf-8")

        res1 = mcp_installer.install_mcp_config(
            "cursor",
            "python",
            ["-m", "mcp.server"],
            config_path=cfg,
            env={"AIOS_MAIL_ENV": "test"},
        )
        assert res1["target"] == "cursor"
        assert res1["backup_path"] is not None
        backup = Path(res1["backup_path"])
        assert backup.exists()
        assert json.loads(backup.read_text(encoding="utf-8")) == original

        content1 = cfg.read_text(encoding="utf-8")
        data = json.loads(content1)
        assert "other-server" in data["mcpServers"]
        assert data["mcpServers"]["aios-mail"] == {
            "command": "python",
            "args": ["-m", "mcp.server"],
            "env": {"AIOS_MAIL_ENV": "test"},
        }

        # 第二次安装应幂等
        mcp_installer.install_mcp_config(
            "cursor",
            "python",
            ["-m", "mcp.server"],
            config_path=cfg,
            env={"AIOS_MAIL_ENV": "test"},
        )
        assert cfg.read_text(encoding="utf-8") == content1


def test_install_codex_toml_merge_and_idempotent():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "config.toml"
        original = '[mcp_servers.other]\ncommand = "echo"\nargs = ["hi"]\n'
        cfg.write_text(original, encoding="utf-8")

        res = mcp_installer.install_mcp_config(
            "codex",
            "python",
            ["-m", "mcp.server"],
            config_path=cfg,
            env={"FOO": "bar"},
        )
        assert res["format"] == "toml"
        assert Path(res["backup_path"]).read_text(encoding="utf-8") == original

        content1 = cfg.read_text(encoding="utf-8")
        assert '[mcp_servers.other]' in content1
        assert '[mcp_servers.aios-mail]' in content1
        assert 'FOO = "bar"' in content1

        # 幂等复写
        mcp_installer.install_mcp_config(
            "codex",
            "python",
            ["-m", "mcp.server"],
            config_path=cfg,
            env={"FOO": "bar"},
        )
        assert cfg.read_text(encoding="utf-8") == content1


def test_install_rollback_on_validation_failure(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "mcp_config.json"
        original = '{"mcpServers": {"keep": {"command": "cmd", "args": []}}}\n'
        cfg.write_text(original, encoding="utf-8")

        def fail_validate(_path: Path, _fmt: str) -> None:
            raise ValueError("simulated validation error")

        monkeypatch.setattr(mcp_installer, "_validate_file", fail_validate)

        with pytest.raises(ValueError, match="simulated validation error"):
            mcp_installer.install_mcp_config(
                "antigravity",
                "python",
                ["-m", "mcp.server"],
                config_path=cfg,
            )

        assert cfg.read_text(encoding="utf-8") == original


def test_unknown_target_raises():
    with pytest.raises(ValueError, match="不支持的目标平台"):
        mcp_installer.install_mcp_config("unknown", "python", ["-m", "mcp.server"])
