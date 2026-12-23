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


def test_dry_run_makes_zero_filesystem_changes():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "mcp.json"
        original = '{"mcpServers": {"keep": {"command": "node", "args": []}}}\n'
        cfg.write_text(original, encoding="utf-8")

        res = mcp_installer.install_mcp_config(
            "cursor",
            "python",
            ["-B", "mcp/server.py"],
            config_path=cfg,
            dry_run=True,
        )
        assert res["dry_run"] is True
        assert res["backup_path"] is None
        assert res["changed"] is True
        assert cfg.read_text(encoding="utf-8") == original
        assert list(Path(tmp).iterdir()) == [cfg]


def test_require_existing_dir_skips_missing_host_dir():
    with tempfile.TemporaryDirectory() as tmp:
        missing_cfg = Path(tmp) / "not-installed-host" / "mcp.json"
        res = mcp_installer.install_mcp_config(
            "workbuddy",
            "python",
            ["-B", "mcp/server.py"],
            config_path=missing_cfg,
            require_existing_dir=True,
        )
        assert res["skipped"] is True
        assert res["reason"] == "host_config_dir_not_found"
        assert not missing_cfg.parent.exists()


def test_cli_mcp_install_delegates_to_core_installer():
    import subprocess
    import sys

    repo_root = Path(__file__).resolve().parents[1]
    cli_path = repo_root / "cli" / "agentmail.py"
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "config.toml"
        original = '[mcp_servers.other]\ncommand = "echo"\nargs = ["ok"]\n'
        cfg.write_text(original, encoding="utf-8")

        # 1. dry-run 不创建备份也不修改文件
        dry_proc = subprocess.run(
            [sys.executable, "-B", str(cli_path), "mcp-install", "--host", "codex", "--config-path", str(cfg), "--dry-run"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        dry_data = json.loads(dry_proc.stdout)
        assert dry_data["ok"] is True
        assert dry_data["results"][0]["dry_run"] is True
        assert dry_data["results"][0]["backup_path"] is None
        assert list(Path(tmp).iterdir()) == [cfg]

        # 2. 正式写入：带时间戳备份 + 原子合并 + 保留原有 server + 键名统一为 aios-mail
        run_proc = subprocess.run(
            [sys.executable, "-B", str(cli_path), "mcp-install", "--host", "codex", "--config-path", str(cfg)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        run_data = json.loads(run_proc.stdout)
        assert run_data["ok"] is True
        item = run_data["results"][0]
        assert item["server_key"] == "aios-mail"
        assert item["backup_path"] is not None
        assert Path(item["backup_path"]).read_text(encoding="utf-8") == original
        written = cfg.read_text(encoding="utf-8")
        assert "[mcp_servers.other]" in written
        assert "[mcp_servers.aios-mail]" in written
