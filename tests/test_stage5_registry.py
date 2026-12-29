import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import registry as rg


def stage_json(stage_id="demo_v2", name="演示 v2"):
    return {
        "schema_version": 2, "stage_id": stage_id, "name": name,
        "scenarios": ["bull"],
        "open_condition": ["1 == 1"],
        "buy_condition": ["close > ma(close, 5)"],
        "stop_loss": ["close < ma(close, 10)"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.95"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.10"},
    }


def make_stage(tmp_path, stage_id="demo_v2"):
    p = tmp_path / f"{stage_id}.stage.json"
    p.write_text(json.dumps(stage_json(stage_id), ensure_ascii=False), encoding="utf-8")
    return p


def test_import_defaults_unvalidated_and_copies(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    entry = reg.import_stage(make_stage(tmp_path))
    assert entry.status == "unvalidated"
    assert entry.scenario_list == ("bull",)
    assert entry.stage_hash == rg.file_sha256(root / entry.file)
    assert (root / entry.file).exists()
    assert not reg.is_live_eligible(entry.stage_id)
    assert reg.get(entry.stage_id).status == "unvalidated"


def test_import_same_name_requires_overwrite(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    reg.import_stage(make_stage(tmp_path))
    with pytest.raises(ValueError):
        reg.import_stage(make_stage(tmp_path))
    # overwrite explicitly resets status
    reg.mark_manual_approved("demo_v2", "先放行")
    reg.import_stage(make_stage(tmp_path), overwrite=True)
    assert reg.get("demo_v2").status == "unvalidated"


def test_category_priority_and_artifacts_are_global(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    reg.import_stage(make_stage(tmp_path))
    reg.set_category("demo_v2", "short")
    reg.set_priority("demo_v2", 5)
    assert reg.get("demo_v2").category == "short"
    assert reg.get("demo_v2").priority == 5
    reg2 = rg.StageRegistry(root)
    assert reg2.get("demo_v2").priority == 5
    assert len(reg2.list_entries()) == 1


def test_file_hash_change_invalidates_validation_and_manual(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    entry = reg.import_stage(make_stage(tmp_path))
    reg.record_validation("demo_v2", {
        "trading_days": 60, "closed_trades": 5, "total_return": 0.1,
        "start_date": "2026-01-01", "end_date": "2026-04-01",
        "stage_hash": entry.stage_hash, "pool_hash": reg.pool_hash,
    })
    assert reg.get("demo_v2").status == "validated"
    # mutate stage content
    f = root / entry.file
    d = json.loads(f.read_text(encoding="utf-8"))
    d["name"] = "改过了"
    f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    refreshed = reg.refresh_hash("demo_v2")
    assert refreshed.status == "unvalidated"
    assert not reg.is_live_eligible("demo_v2")


def test_manual_approval_requires_reason_and_pool_binding(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    reg.import_stage(make_stage(tmp_path))
    with pytest.raises(ValueError):
        reg.mark_manual_approved("demo_v2", "  ")
    e = reg.mark_manual_approved("demo_v2", "测试用，接受风险")
    assert e.status == "manual_approved"
    assert e.manual_approval["reason"] == "测试用，接受风险"
    assert e.manual_approval["stage_hash"] == e.stage_hash
    assert reg.is_live_eligible("demo_v2")


def test_pool_change_invalidates_existing_validation(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    e = reg.import_stage(make_stage(tmp_path))
    reg.record_validation("demo_v2", {
        "trading_days": 60, "closed_trades": 5, "total_return": 0.1,
        "start_date": "2026-01-01", "end_date": "2026-04-01",
        "stage_hash": e.stage_hash, "pool_hash": reg.pool_hash,
    })
    assert reg.get("demo_v2").status == "validated"
    reg.set_pool_boards({"main", "chinext"})
    assert reg.get("demo_v2").status == "unvalidated"
    assert not reg.is_live_eligible("demo_v2")


def test_pool_hash_deterministic_and_boards_persisted(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    assert reg.pool_boards == frozenset({"main"})
    reg.set_pool_boards({"chinext", "main"})
    reg2 = rg.StageRegistry(root)
    assert reg2.pool_boards == frozenset({"main", "chinext"})
    assert reg2.pool_hash == reg.pool_hash
    assert reg2.pool_hash != rg.StageRegistry(tmp_path / "other").pool_hash


def test_invalidation_removes_old_validation_ledger(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    entry = reg.import_stage(make_stage(tmp_path))
    ledger = root / "sim" / "validation" / "demo_v2" / "account.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("{}", encoding="utf-8")
    reg.set_pool_boards({"main", "chinext"})
    assert not ledger.exists()
    # overwrite also resets the old validation ledger
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("{}", encoding="utf-8")
    reg.import_stage(make_stage(tmp_path), overwrite=True)
    assert not ledger.exists()
    # stage hash change also removes the old ledger
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("{}", encoding="utf-8")
    f = root / entry.file
    d = json.loads(f.read_text(encoding="utf-8"))
    d["scenarios"] = ["bear"]
    f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    refreshed = reg.refresh_hash("demo_v2")
    assert not ledger.exists()
    assert refreshed.scenario_list == ("bear",)
