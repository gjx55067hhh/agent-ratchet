"""Tests for A2A Task state machine, bare-spawn denominator accounting, and silence checks."""

from datetime import datetime, timedelta
from pathlib import Path
import pytest

from dispatch_gateway.gates import make_taskbook
from dispatch_gateway.ledger import Ledger, LedgerError


def test_a2a_task_lifecycle_open_bind_report_close(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    t0 = datetime(2026, 12, 23, 10, 0, 0)
    _, tb, _ = make_taskbook(title="Audit Auth", prompt="Audit src/auth.py", kind="audit", pool="api", needs=["independent"])
    entry = ledger.open(title="Audit Auth", pool="api", model="model-reasoner", kind="audit", needs=["independent"], taskbook_text=tb, via_gateway=True, now=t0)
    assert entry["a2a"]["state"] == "TASK_STATE_SUBMITTED"

    entry = ledger.bind(entry["id"], "api-w1", now=t0 + timedelta(seconds=1))
    assert entry["a2a"]["state"] == "TASK_STATE_WORKING"

    entry = ledger.report(entry["id"], "50% complete", now=t0 + timedelta(seconds=5))
    assert len(entry["a2a"]["history"]) == 1

    entry = ledger.close(entry["id"], "audit report saved exit 0", now=t0 + timedelta(seconds=12))
    assert entry["a2a"]["state"] == "TASK_STATE_COMPLETED"
    assert len(entry["a2a"]["artifacts"]) == 1


def test_close_rejects_short_evidence(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    _, tb, _ = make_taskbook(title="Short", prompt="Check src/x.py", kind="code", pool="remote")
    e = ledger.open(title="Short", pool="remote", model="model-flash", kind="code", taskbook_text=tb, via_gateway=True)
    with pytest.raises(LedgerError):
        ledger.close(e["id"], "ok")


def test_bare_spawn_denominator_accounting_and_diff(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.record(title="A1", pool="api", model="model-reasoner", kind="audit", note="ok")
    ledger.record(title="R1", pool="remote", model="model-flash", kind="code", note="ok")
    ledger.record(title="S1", pool="subagent", model="model-main", kind="teaching", note="ok")

    # Without bare spawns: 2/3 = 66.7% PASS
    a0 = ledger.audit(bare_spawns=0)
    assert a0["verdict"] == "PASS"
    assert a0["non_subagent_share"] == round(2 / 3, 4)

    # With 2 bare spawns in denominator: 2/5 = 40.0% FAIL
    a2 = ledger.audit(bare_spawns=2)
    assert a2["verdict"] == "FAIL"
    assert a2["denominator"] == 5

    diff = ledger.diff_bare_spawns(["rogue-worker-99"])
    assert diff["bare_spawns"] == ["rogue-worker-99"]


def test_silence_alarm_triggers_after_interval(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    t0 = datetime(2026, 12, 23, 10, 0, 0)
    _, tb, _ = make_taskbook(title="Long Job", prompt="Run scripts/job.py", kind="ops", pool="remote")
    e = ledger.open(title="Long Job", pool="remote", model="model-flash", kind="ops", taskbook_text=tb, via_gateway=True, report_interval_min=10, now=t0)
    ledger.bind(e["id"], "remote-w1", now=t0)
    assert ledger.check_silence(now=t0 + timedelta(minutes=5)) == []
    alarms = ledger.check_silence(now=t0 + timedelta(minutes=15))
    assert len(alarms) == 1
