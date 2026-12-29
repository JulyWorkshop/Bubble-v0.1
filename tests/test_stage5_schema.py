import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage4.schema import StageValidationError
from bubble.stage5 import schema as s5


def base_v2():
    return {
        "schema_version": 2,
        "stage_id": "demo_v2",
        "name": "演示 v2",
        "scenarios": ["bull", "oscillation"],
        "open_condition": ["1 == 1"],
        "buy_condition": ["close > ma(close, 5)"],
        "stop_loss": ["close < ma(close, 10)"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.95"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.10"},
    }


def test_valid_v2_loads_and_keeps_spec():
    spec = s5.load_stage_dict(base_v2())
    assert spec.stage_id == "demo_v2"
    assert spec.scenarios == ("bull", "oscillation")
    assert spec.spec.stage_id == "demo_v2"
    assert spec.spec.buy_conditions[0].source == "close > ma(close, 5)"


@pytest.mark.parametrize(
    "scenarios,path",
    [
        (None, "scenarios"),
        ([], "scenarios"),
        ("bull", "scenarios"),
        (["insufficient"], "scenarios[0]"),
        (["bull", "bull"], "scenarios[0]"),
        (["bull", "sideways"], "scenarios[1]"),
        (["bull", 1], "scenarios[1]"),
    ],
)
def test_scenarios_validation_paths(scenarios, path):
    data = base_v2()
    if scenarios is None:
        data.pop("scenarios")
    else:
        data["scenarios"] = scenarios
    errors = s5.validate_stage_dict(data)
    assert any(e["path"] == path for e in errors), errors


def test_v1_file_is_rejected_for_stage5():
    data = base_v2()
    data["schema_version"] = 1
    data.pop("scenarios")
    errors = s5.validate_stage_dict(data)
    assert {e["path"] for e in errors} >= {"schema_version", "scenarios"}


def test_unknown_key_still_reported():
    data = base_v2()
    data["foo"] = 1
    errors = s5.validate_stage_dict(data)
    assert any(e["path"] == "foo" for e in errors), errors


def test_expression_errors_still_point_to_nested_path():
    data = base_v2()
    data["buy_condition"] = ["close > ma(close, 5"]
    errors = s5.validate_stage_dict(data)
    assert any(e["path"] == "buy_condition[0]" for e in errors), errors


def test_load_stage_file_requires_matching_filename(tmp_path):
    path = tmp_path / "other.stage.json"
    path.write_text(json.dumps(base_v2(), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(StageValidationError):
        s5.load_stage_file(path)
    ok = tmp_path / "demo_v2.stage.json"
    ok.write_text(json.dumps(base_v2(), ensure_ascii=False), encoding="utf-8")
    assert s5.load_stage_file(ok).stage_id == "demo_v2"


def test_load_stage_dict_raises_with_error_list():
    data = base_v2()
    data["scenarios"] = []
    with pytest.raises(StageValidationError) as ei:
        s5.load_stage_dict(data)
    assert ei.value.errors[0]["path"] == "scenarios"
