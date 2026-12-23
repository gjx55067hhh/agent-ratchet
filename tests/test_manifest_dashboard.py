"""Tests for auto-generated manifest validation and standalone HTML dashboard."""

from pathlib import Path

from dispatch_gateway.config import load_config
from dispatch_gateway.dashboard import generate_dashboard
from dispatch_gateway.ledger import Ledger
from dispatch_gateway.manifest import generate_manifest, validate_manifest
from dispatch_gateway.router import Router


def test_manifest_generation_and_validation(tmp_path: Path) -> None:
    cfg = load_config()
    ledger = Ledger(tmp_path / "ledger.jsonl")
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    ledger.record(title="T1", pool="api", model="model-reasoner", kind="audit", note="done")

    path, manifest, errs = generate_manifest(ledger, router, out_dir=tmp_path / "manifests")
    assert path is not None and path.exists()
    assert errs == []
    assert manifest["ledger_rows"] == 1
    assert manifest["pools"]["api"]["total"] == 1

    # Corrupt manifest triggers validation error
    bad = dict(manifest)
    del bad["wip"]
    assert validate_manifest(bad)


def test_dashboard_html_output(tmp_path: Path) -> None:
    cfg = load_config()
    ledger = Ledger(tmp_path / "ledger.jsonl")
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    ledger.record(title="T1", pool="api", model="model-reasoner", kind="audit", note="ok")
    ledger.record(title="T2", pool="remote", model="model-flash", kind="code", note="ok")

    out = generate_dashboard(ledger, router, tmp_path / "report.html")
    assert out.exists()
    content = out.read_text(encoding="utf-8")
    assert "Agent Ratchet" in content
    assert "AUDIT PASS" in content
    assert "TASK_STATE_COMPLETED" in content
