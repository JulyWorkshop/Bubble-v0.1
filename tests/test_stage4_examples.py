"""Stage 4 示例 stage、Skill 与规则文档的离线守卫测试。

覆盖 Task 7 交付：
- 两个示例必须存在、文件名与 stage_id 一致、严格 JSON、字段/表达式符合任务约定；
- 通过 `load_stage_file` / `validate_stage_dict` 与 `python -m bubble.stage4 validate ... --json` 校验；
- Skill 的 frontmatter、schema/DSL 关键内容、完整示例与示例文件一致、安装/限制说明；
- 规则勘误/运行手册的关键口径与旧文档顶部勘误。

不跑真实行情/全市场回测（Task 8）；全部离线、不联网、不写真实账本/输出。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from bubble.stage4.schema import (
    StageSpec,
    load_stage_file,
    validate_stage_dict,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "stages" / "generated" / "examples"
SKILL_DIR = REPO_ROOT / "skills" / "bubble-stage-author"
SKILL_PATH = SKILL_DIR / "SKILL.md"
REFERENCE_PATH = SKILL_DIR / "references" / "stage-v2-reference.md"
RUNBOOK_PATH = REPO_ROOT / "docs" / "stage4-runbook.md"
CORRECTIONS_PATH = REPO_ROOT / "docs" / "rule-corrections.md"
README_PATH = REPO_ROOT / "README.md"

EXPECTED_EXAMPLES: dict[str, dict[str, Any]] = {
    "ma_cross_volume": {
        "open_condition": ["market_close > ma(market_close,20)"],
        "buy_condition": [
            "ma(close,5) > ma(close,20)",
            "volume > ma(volume,5) * 1.5",
        ],
        "stop_loss": ["close < ma(close,20)"],
        "close_condition": {"direction": "down", "price": "entry_price"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.10"},
    },
    "breakout_20": {
        "open_condition": ["1 == 1"],
        "buy_condition": [
            "close > highest(shift(close,1), 20)",
            "volume > ma(volume,20)",
        ],
        "stop_loss": ["close < entry_price * 0.95"],
        "close_condition": {"direction": "down", "price": "entry_price"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.15"},
    },
}

TOP_LEVEL_KEYS = {
    "schema_version",
    "stage_id",
    "name",
    "description",
    "open_condition",
    "buy_condition",
    "stop_loss",
    "close_condition",
    "take_profit",
}
FORBIDDEN_TOP_KEYS = {
    "entry_timing",
    "exit_timing",
    "signal_depends_on_close",
    "data_dependencies",
    "timing",
    "code",
    "open_conditions",
    "buy_conditions",
}


def _strict_json(path: Path) -> Any:
    """读取严格 JSON：拒绝重复键与 NaN/Infinity 常量（示例文件必须干净）。"""

    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise AssertionError(f"{path.name} 含重复键：{key}")
            result[key] = value
        return result

    def reject_constant(token: str) -> Any:
        raise AssertionError(f"{path.name} 含非标准 JSON 常量：{token}")

    return json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=no_duplicates,
        parse_constant=reject_constant,
    )


def _run_validate_json(path: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "bubble.stage4", "validate", str(path), "--json"],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )


def _json_blocks(text: str) -> list[dict[str, Any]]:
    blocks = re.findall(r"```json\n(.*?)\n```", text, flags=re.S)
    return [json.loads(block) for block in blocks]


def _combined_skill_text() -> str:
    return SKILL_PATH.read_text(encoding="utf-8") + "\n" + REFERENCE_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 示例 stage：文件、字段与 API 校验
# ---------------------------------------------------------------------------


def test_examples_directory_contains_exactly_the_two_examples() -> None:
    assert EXAMPLES_DIR.is_dir()
    assert sorted(path.name for path in EXAMPLES_DIR.iterdir() if path.is_file()) == [
        "breakout_20.stage.json",
        "ma_cross_volume.stage.json",
    ]


@pytest.mark.parametrize("stage_id", sorted(EXPECTED_EXAMPLES))
def test_example_strict_json_has_exact_machine_fields(stage_id: str) -> None:
    path = EXAMPLES_DIR / f"{stage_id}.stage.json"
    assert path.is_file()
    raw = _strict_json(path)
    assert isinstance(raw, dict)
    assert set(raw) == TOP_LEVEL_KEYS
    assert not (set(raw) & FORBIDDEN_TOP_KEYS)
    assert raw["schema_version"] == 1 and type(raw["schema_version"]) is int
    assert raw["stage_id"] == stage_id
    assert re.fullmatch(r"[a-z][a-z0-9_]{1,63}", raw["stage_id"])
    assert isinstance(raw["name"], str) and raw["name"].strip() and len(raw["name"]) <= 100
    assert "示例" in raw["name"] and "非推荐" in raw["name"]
    assert isinstance(raw["description"], str) and len(raw["description"]) <= 2000
    assert "不是投资建议" in raw["description"]
    assert "不代表策略已验证有效或能获得收益" in raw["description"]
    for field in ("open_condition", "buy_condition", "stop_loss"):
        assert isinstance(raw[field], list) and raw[field]
        assert all(isinstance(expr, str) and expr.strip() for expr in raw[field])
    assert set(raw["close_condition"]) == {"direction", "price"}
    assert set(raw["take_profit"]) == {"direction", "price"}
    assert raw["close_condition"]["direction"] in {"up", "down"}
    assert raw["take_profit"]["direction"] == "up"
    assert validate_stage_dict(raw) == []
    assert validate_stage_dict(raw, path=str(path)) == []


@pytest.mark.parametrize("stage_id", sorted(EXPECTED_EXAMPLES))
def test_example_loads_via_schema_and_matches_required_conditions(stage_id: str) -> None:
    expected = EXPECTED_EXAMPLES[stage_id]
    path = EXAMPLES_DIR / f"{stage_id}.stage.json"
    spec = load_stage_file(path)
    assert isinstance(spec, StageSpec)
    assert spec.schema_version == 1
    assert spec.stage_id == stage_id
    assert spec.name.startswith("示例") and "非推荐" in spec.name
    assert spec.description.strip()

    assert [item.source for item in spec.open_conditions] == expected["open_condition"]
    assert [item.source for item in spec.buy_conditions] == expected["buy_condition"]
    assert [item.source for item in spec.stop_loss] == expected["stop_loss"]
    assert spec.close_condition.direction == expected["close_condition"]["direction"]
    assert spec.close_condition.price.source == expected["close_condition"]["price"]
    assert spec.take_profit.direction == expected["take_profit"]["direction"]
    assert spec.take_profit.price.source == expected["take_profit"]["price"]
    assert spec.take_profit.direction == "up"


@pytest.mark.parametrize("stage_id", sorted(EXPECTED_EXAMPLES))
def test_example_validates_via_cli_json_without_writing_files(stage_id: str, tmp_path: Path) -> None:
    path = EXAMPLES_DIR / f"{stage_id}.stage.json"
    proc = _run_validate_json(path, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == ""
    lines = proc.stdout.splitlines()
    assert len(lines) == 1, proc.stdout
    assert json.loads(lines[0]) == {
        "ok": True,
        "stage_id": stage_id,
        "errors": [],
        "warnings": [],
    }
    assert "Traceback" not in proc.stdout + proc.stderr
    assert list(tmp_path.iterdir()) == []  # validate 只读，不在 cwd 写任何产物


# ---------------------------------------------------------------------------
# Skill：frontmatter、完整示例一致性、schema/DSL 与限制说明
# ---------------------------------------------------------------------------


def test_skill_frontmatter_and_installation_instructions() -> None:
    assert SKILL_PATH.is_file() and REFERENCE_PATH.is_file()
    text = SKILL_PATH.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    frontmatter = text.split("---\n", 2)[1]
    assert re.search(r"^name:\s*bubble-stage-author\s*$", frontmatter, flags=re.M)
    desc_match = re.search(r"^description:\s*(.+)$", frontmatter, flags=re.M)
    assert desc_match is not None
    description = desc_match.group(1).strip()
    assert description.startswith("Use when")
    assert len(description) <= 1024
    assert "stage v2" in description
    for token in (
        "不需要项目文件夹",
        "人工导入",
        "Bubble exe",
        "不要写入 `stages/generated/`",
        "references/stage-v2-reference.md",
        "python -m bubble.stage4 validate",
        "stock-backtest",
        "不写任意",
        "不接 API",
        "不承诺收益",
        "不是推荐",
        "output/stage4/<具体子目录>",
        "runbook §2.4",
    ):
        assert token in text, f"SKILL.md 缺少：{token}"
    assert "references/stage-v2-reference.md" in text
    assert "references/" in text  # 安装时保留 references


def test_skill_quick_reference_covers_schema_dsl_and_safety() -> None:
    combined = _combined_skill_text()
    for key in TOP_LEVEL_KEYS:
        assert key in combined, f"Skill 缺少顶层键说明：{key}"
    for func in ("ma", "ema", "rsi", "atr", "std", "highest", "lowest", "shift", "count", "abs", "min", "max"):
        assert f"{func}(" in combined, f"Skill 缺少函数：{func}"
    for column in (
        "open",
        "high",
        "low",
        "close",
        "volume",
        "amount",
        "prev_close",
        "market_close",
        "up_count",
        "limit_down_count",
        "entry_price",
        "holding_days",
    ):
        assert column in combined, f"Skill 缺少列：{column}"
    for token in (
        "原始数据缺失",
        "算术非有限",
        "停牌",
        "nonfinite_events",
        "strict-nonfinite",
        "预热",
        "T+1",
        "close_condition",
        "take_profit",
        "stop_loss",
        "errors[].path",
        "entry_timing",
        "不写任意 Python",
        "K 线分",
        "仅示例",
        "非推荐",
        "Bubble exe",
        "--start",
    ):
        assert token in combined, f"Skill 包缺少：{token}"
    assert "schema_version" in combined


def test_skill_full_example_blocks_match_example_files() -> None:
    actual = {stage_id: _strict_json(EXAMPLES_DIR / f"{stage_id}.stage.json") for stage_id in EXPECTED_EXAMPLES}
    skill_blocks = _json_blocks(SKILL_PATH.read_text(encoding="utf-8"))
    ref_blocks = _json_blocks(REFERENCE_PATH.read_text(encoding="utf-8"))
    assert [block["stage_id"] for block in skill_blocks] == ["ma_cross_volume"]
    # v0.1 Skill examples add the new top-level schema_version=2 + scenarios,
    # while the frozen Stage4 v1 example files stay v1. Compare the rule fields.
    def _rule_fields(block, expected):
        out = {k: v for k, v in block.items() if k not in ("schema_version", "scenarios")}
        out["schema_version"] = 1
        return out == expected
    assert skill_blocks[0]["schema_version"] == 2
    assert skill_blocks[0]["scenarios"]
    assert _rule_fields(skill_blocks[0], actual["ma_cross_volume"])
    assert {block["stage_id"] for block in ref_blocks} == set(EXPECTED_EXAMPLES)
    for block in ref_blocks:
        assert block["schema_version"] == 2
        assert _rule_fields(block, actual[block["stage_id"]])


# ---------------------------------------------------------------------------
# 规则勘误、运行手册与旧文档顶部勘误
# ---------------------------------------------------------------------------


def test_rule_corrections_covers_misrecord_and_migration() -> None:
    text = CORRECTIONS_PATH.read_text(encoding="utf-8")
    for token in (
        "次日开盘",
        "误记",
        "21:25",
        "收盘价",
        "T+1",
        "orders.csv",
        "6 列",
        "pending_order",
        "stop_loss_price",
        "take_profit_price",
        "阶段 3",
        "永久组合",
        "家庭",
        "risk_study",
        "不迁移",
        "docs/stage-formula-standard.md",
        "stage v2",
        "投资建议",
        "不构成收益承诺",
        "无 UI",
        "不接 TuShare",
        "旧 paper/pipeline 已迁移",
        "legacy",
        "真实旧账本",
        "permanent",
        "household",
        "risk_study",
        "bubble/portfolio.py",
        "tests/test_portfolio.py",
        "首日开盘",
        "阶段1-闭环验证-design.md",
    ):
        assert token in text, f"rule-corrections.md 缺少：{token}"
    assert "不存在任何把“次日开盘”当作现行规则的成交路径" in text


def test_stage4_runbook_covers_actual_cli_files_and_semantics() -> None:
    text = RUNBOOK_PATH.read_text(encoding="utf-8")
    for token in (
        "validate",
        "stock-backtest",
        "etf-backtest",
        "--strict-nonfinite",
        "--data-dir",
        "--index-path",
        "--breadth-path",
        "--etf-cache-dir",
        "--codes",
        "--overwrite",
        "summary.json",
        "daily_equity.csv",
        "trades.csv",
        "candidates.csv",
        "positions.csv",
        "yearly.csv",
        "report.md",
        "etf_comparison.csv",
        "daily_<code>.csv",
        "trades_<code>.csv",
        "final_equity",
        "final_equity_after_sell",
        "net_after_sell",
        "rank",
        "selected",
        "blocked_closes",
        "blocked_take_profits",
        "blocked_stops",
        "nonfinite_events",
        "nonfinite_by_rule",
        "strict_nonfinite",
        "非有限",
        "不穿透",
        "外部",
        "预热",
        "前复权",
        "K 线分",
        "旧固定阈值",
        "WorkBuddy",
        "Task 8",
        "docs/stage4-validation-report.md",
        "仅示例",
        "非推荐",
        "不构成收益承诺",
        "不构成投资建议",
        "不接 API",
        "不接 TuShare",
        "无 UI",
        "旧 paper/pipeline 已迁移",
        "legacy",
        "permanent",
        "household",
        "risk_study",
        "UI/exe",
        "5368",
        "3700",
        "--help",
        "output/stage4/<具体子目录>",
        "validation-artifacts",
        "Stage 4 选股回测报告",
        "非全市场",
        "requested_start",
        "requested_end",
        "I-1",
        "重复键",
        "未引用广度时不读",
        "信封顶层没有",
        "bubble/portfolio.py",
        "tests/test_portfolio.py",
        "不可达",
    ):
        assert token in text, f"stage4-runbook.md 缺少：{token}"
    assert "没有顶层 `final_equity`" in text
    assert "没有顶层 `nonfinite_events`" in text


@pytest.mark.parametrize(
    "relative",
    [
        "docs/superpowers/specs/2026-12-20-bubble-回测引擎-design.md",
        "docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md",
        "docs/superpowers/specs/2026-12-20-bubble-阶段1-闭环验证-design.md",
        "docs/superpowers/specs/2026-12-21-bubble-阶段2-模拟盘与双层状态机-design.md",
        "docs/superpowers/specs/2026-12-21-bubble-阶段3-风控与仓位管理-design.md",
        "docs/stage-formula-standard.md",
        "docs/stage2-runbook.md",
        "docs/stage3-runbook.md",
        "docs/stages/尾盘绝技.md",
    ],
)
def test_old_docs_have_top_errata(relative: str) -> None:
    path = REPO_ROOT / relative
    text = path.read_text(encoding="utf-8")
    head = "\n".join(text.splitlines()[:25])
    assert "勘误块" in head, f"{relative} 顶部缺少勘误块"
    assert "收盘" in head
    assert "docs/rule-corrections.md" in text


def test_old_history_is_preserved_for_test_formula() -> None:
    spec = (REPO_ROOT / "docs/superpowers/specs/2026-12-20-bubble-尾盘绝技公式-design.md").read_text(
        encoding="utf-8"
    )
    assert "标准 stage 公式" in spec
    assert "**与回测引擎的关系**" in spec
    # 旧 timing 段落是历史 oracle，不能被勘误改写。
    assert "按防未来函数规则应回退到**次日开盘成交**" in spec
    assert "勘误块" in "\n".join(spec.splitlines()[:25])
    standard = (REPO_ROOT / "docs/stage-formula-standard.md").read_text(encoding="utf-8")
    assert "历史归档" in standard
    assert "不再作为 Stage 4 的格式或规则真源" in standard
    assert "2. 写法约定" in standard and "4. 外部依赖声明规则" in standard
    stage1 = (REPO_ROOT / "docs/superpowers/specs/2026-12-20-bubble-阶段1-闭环验证-design.md").read_text(
        encoding="utf-8"
    )
    assert "`stage.TIMINGS` 只有 `尾盘` / `次日开盘`" in stage1
    assert "若当日 `low_qfq <= stop_loss_price`" in stage1
    assert "旧 Stage 1 多标的资产配置 `bubble/portfolio.py`" in "\n".join(stage1.splitlines()[:20])


def test_migrated_runbooks_do_not_instruct_next_open_for_paper() -> None:
    stage2 = (REPO_ROOT / "docs/stage2-runbook.md").read_text(encoding="utf-8")
    stage3 = (REPO_ROOT / "docs/stage3-runbook.md").read_text(encoding="utf-8")
    assert "6 列" in stage2 and "order_date = exec_date = T" in stage2
    assert "下一委托：无（不生成次日委托，成交均在 T 日收盘）" in stage2
    assert "首日不会成交" not in stage2
    assert "只生成\"次日开盘\"委托" not in stage2
    assert "首日即可按 T 日收盘价成交" in stage2
    # 阶段 3：仅 paper 相关行迁移；永久/家庭保留；关键旧 next-open 指令已清除。
    assert "次日开盘按新权益重算目标再下卖单" not in stage3
    assert "正常路径 T+1 结构上满足（信号在前一收盘、成交在次日开盘）" not in stage3
    assert "T 日收盘价执行" in stage3
    assert "永久组合月末再平衡/贡献日仍按本设计在次一交易日**开盘**执行" in stage3
    assert "风控 overlay 仍未验证、不推荐默认启用" in stage3


def test_duplicate_key_error_path_is_not_documented_as_root() -> None:
    """重复键的 path 是重复键所在 JSON 路径，不是 `$`；三份文档都不得反写。"""

    root_markers = ("`$`：", "| `$` |", "根错误为 `$`", "`$` 根错误")
    for path in (SKILL_PATH, REFERENCE_PATH, RUNBOOK_PATH):
        text = path.read_text(encoding="utf-8")
        assert "重复键" in text, f"{path.name} 缺少重复键说明"
        assert "name" in text and "take_profit.price" in text
        root_lines = [line for line in text.splitlines() if any(marker in line for marker in root_markers)]
        assert root_lines, f"{path.name} 缺少根错误说明"
        offending = [
            line
            for line in root_lines
            if "重复键" in line and "不是 `$`" not in line
        ]
        assert offending == [], f"{path.name} 把重复键误写成根错误：{offending}"
        # 至少要有一处明确说明重复键“不是 $”/使用键路径。
        assert any("不是 `$`" in line and "重复键" in line for line in text.splitlines()), path.name


def test_runbook_stale_commands_conditional_breadth_and_final_equity_wording() -> None:
    text = RUNBOOK_PATH.read_text(encoding="utf-8")
    assert "--data-path" not in text
    assert "未引用广度时不读" in text
    assert "`require_breadth=true`" in text
    assert "信封顶层没有 `final_equity`" in text
    # 修复后的实际 flags 必须仍在。
    for flag in ("--data-dir", "--index-path", "--breadth-path", "--etf-cache-dir"):
        assert flag in text


def test_portfolio_nonmigration_scope_is_documented() -> None:
    corrections = CORRECTIONS_PATH.read_text(encoding="utf-8")
    runbook = RUNBOOK_PATH.read_text(encoding="utf-8")
    for text, name in ((corrections, "rule-corrections.md"), (runbook, "stage4-runbook.md")):
        for token in ("bubble/portfolio.py", "tests/test_portfolio.py", "不迁移", "首日开盘", "下一交易日开盘"):
            assert token in text, f"{name} 缺少 portfolio 范围说明：{token}"
        assert "阶段 3" in text and "permanent" in text and "household" in text and "risk_study" in text


def test_breakout_stop_loss_priority_note_is_present() -> None:
    reference = REFERENCE_PATH.read_text(encoding="utf-8")
    runbook = RUNBOOK_PATH.read_text(encoding="utf-8")
    assert "不可达" in reference and "不可达" in runbook
    for text, name in ((reference, "reference"), (runbook, "runbook")):
        assert "close_condition" in text and "entry_price * 0.95" in text
        assert "不穿透" in text or "阻断" in text


def test_root_readme_overview_and_stage4_links() -> None:
    assert README_PATH.is_file(), "缺少根 README.md"
    text = README_PATH.read_text(encoding="utf-8")
    for token in (
        "Bubble V0.1",
        "阶段 1",
        "阶段 2",
        "阶段 3",
        "阶段 4",
        "skills/bubble-stage-author/SKILL.md",
        "docs/stage4-runbook.md",
        "docs/rule-corrections.md",
        "docs/stage4-validation-report.md",
        "Task 8",
        "无 UI",
        "不接 TuShare",
        "不构成收益承诺或投资建议",
        "bubble/portfolio.py",
        "docs/stage3-validation-report.md",
    ):
        assert token in text, f"README.md 缺少：{token}"
    # Task 8 完成后 README 已由 controller 同步真实状态与示例近全亏披露；
    # 不再保留旧的“待 Task 8 / 不代表这些已通过”占位文案。
    assert "示例策略全市场真实运行近全亏" in text
    assert "2960 tests passed" in text
    assert "真实全市场验收待 Task 8" not in text
    assert "本 README 不代表这些已通过" not in text
