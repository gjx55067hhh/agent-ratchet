"""End-to-end CLI tests covering route, run, manifest, audit, dashboard, demo, self-test, and mock safety guard."""

from pathlib import Path

import pytest

from dispatch_gateway.cli import main


def test_cli_self_test() -> None:
    assert main(["self-test"]) == 0


def test_cli_demo_and_dashboard(tmp_path: Path) -> None:
    out_html = tmp_path / "demo.html"
    assert main(["demo", "--out", str(out_html)]) == 0
    assert out_html.exists()
    html = out_html.read_text(encoding="utf-8")
    assert "AUDIT PASS" in html


def test_cli_run_refuses_mock_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.delenv("DISPATCH_GATEWAY_ALLOW_MOCK", raising=False)
    sd = str(tmp_path / "state")
    rc = main(["--state-dir", sd, "run", "修这个bug"])
    assert rc == 2
    assert "MOCK_POOL_DISABLED" in capsys.readouterr().out


def test_cli_run_route_manifest_audit_flow(tmp_path: Path) -> None:
    sd = str(tmp_path / "state")
    assert main(["--state-dir", sd, "route", "--kind", "audit", "--needs", "independent", "--json"]) == 0
    assert main([
        "--state-dir", sd, "run", "--allow-mock",
        "--kind", "audit", "--needs", "independent",
        "--title", "CLI Audit", "--prompt", "Audit src/router.py",
    ]) == 0
    assert main([
        "--state-dir", sd, "--allow-mock", "run",
        "--kind", "code", "--needs", "remote-repo",
        "--title", "CLI Code", "--prompt", "Update src/gates.py",
    ]) == 0
    assert main(["--state-dir", sd, "manifest"]) == 0
    assert main(["--state-dir", sd, "audit"]) == 0
    assert main(["--state-dir", sd, "friction"]) == 0
    assert main(["--state-dir", sd, "a2a-card"]) == 0
