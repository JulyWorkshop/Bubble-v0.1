"""bubble.scenario 的单元测试：纯内存合成指数/广度帧，离线、不读写真实数据目录。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pandas as pd
import pytest

from bubble.scenario import (
    DEFAULT_SCENARIO_CONFIG_PATH,
    PROJECT_ROOT,
    SCENARIOS,
    ScenarioConfig,
    evaluate_scenario_frame,
    load_scenario_config,
)

DAY0 = "2024-01-02"


def _idx(closes: Sequence[float]) -> pd.DataFrame:
    """构造连续工作日指数帧（date, market_close）。"""
    dates = pd.bdate_range(DAY0, periods=len(closes))
    return pd.DataFrame({"date": dates, "market_close": list(closes)})


def _br(
    n: int,
    up: int | Sequence[int] = 2000,
    down: int | Sequence[int] = 5,
) -> pd.DataFrame:
    """构造 n 个连续工作日的广度帧（date, up_count, limit_down_count, total）。"""
    dates = pd.bdate_range(DAY0, periods=n)
    ups = [up] * n if isinstance(up, int) else list(up)
    downs = [down] * n if isinstance(down, int) else list(down)
    return pd.DataFrame({
        "date": dates,
        "up_count": ups,
        "limit_down_count": downs,
        "total": [5000] * n,
    })


# --------------------------------------------------------------- 常量与配置


def test_module_constants():
    assert SCENARIOS == ("bull", "oscillation", "bear", "insufficient")
    assert PROJECT_ROOT == Path(__file__).resolve().parent.parent
    assert DEFAULT_SCENARIO_CONFIG_PATH == PROJECT_ROOT / "config" / "scenario_rules.json"
    assert DEFAULT_SCENARIO_CONFIG_PATH.is_file()


def test_default_config_file_matches_dataclass_defaults():
    cfg = load_scenario_config()
    assert cfg == ScenarioConfig(
        index_ma_window=5,
        breadth_up_threshold=1800,
        limit_down_threshold=15,
        false_reversal_lookback_days=5,
    )
    assert load_scenario_config(DEFAULT_SCENARIO_CONFIG_PATH) == cfg
    # frozen dataclass：不可变
    with pytest.raises(Exception):
        cfg.index_ma_window = 3  # type: ignore[misc]


def test_load_scenario_config_custom_values_and_bom(tmp_path: Path):
    path = tmp_path / "rules.json"
    payload = {
        "index_ma_window": 3,
        "breadth_up_threshold": 0,
        "limit_down_threshold": 0,
        "false_reversal_lookback_days": 2,
    }
    path.write_text(json.dumps(payload), encoding="utf-8-sig")
    cfg = load_scenario_config(path)
    assert cfg == ScenarioConfig(
        index_ma_window=3,
        breadth_up_threshold=0,
        limit_down_threshold=0,
        false_reversal_lookback_days=2,
    )
    # str 路径同样接受
    assert load_scenario_config(str(path)) == cfg


def test_config_validation(tmp_path: Path):
    # ---- ScenarioConfig 直接构造的取值校验 ----
    with pytest.raises(ValueError, match="index_ma_window"):
        ScenarioConfig(index_ma_window=0)
    with pytest.raises(ValueError, match="index_ma_window"):
        ScenarioConfig(index_ma_window=-5)
    with pytest.raises(ValueError, match="false_reversal_lookback_days"):
        ScenarioConfig(false_reversal_lookback_days=0)
    with pytest.raises(ValueError, match="false_reversal_lookback_days"):
        ScenarioConfig(false_reversal_lookback_days=-1)
    with pytest.raises(ValueError, match="breadth_up_threshold"):
        ScenarioConfig(breadth_up_threshold=-1)
    with pytest.raises(ValueError, match="limit_down_threshold"):
        ScenarioConfig(limit_down_threshold=-1)
    # 非 int（bool/浮点/字符串）一律拒绝
    with pytest.raises(ValueError, match="index_ma_window"):
        ScenarioConfig(index_ma_window=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="index_ma_window"):
        ScenarioConfig(index_ma_window=5.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="breadth_up_threshold"):
        ScenarioConfig(breadth_up_threshold="1800")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="false_reversal_lookback_days"):
        ScenarioConfig(false_reversal_lookback_days=2.5)  # type: ignore[arg-type]

    # ---- load_scenario_config 文件/JSON 校验 ----
    missing = tmp_path / "no_such_rules.json"
    with pytest.raises(ValueError) as excinfo:
        load_scenario_config(missing)
    assert str(missing) in str(excinfo.value)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        load_scenario_config(bad_json)
    assert str(bad_json) in str(excinfo.value)

    not_object = tmp_path / "list.json"
    not_object.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ValueError):
        load_scenario_config(not_object)

    base = {
        "index_ma_window": 5,
        "breadth_up_threshold": 1800,
        "limit_down_threshold": 15,
        "false_reversal_lookback_days": 5,
    }

    def _write(name: str, data: object) -> Path:
        target = tmp_path / name
        target.write_text(json.dumps(data), encoding="utf-8")
        return target

    # 未知键
    unknown = _write("unknown.json", {**base, "hysteresis": 1})
    with pytest.raises(ValueError) as excinfo:
        load_scenario_config(unknown)
    assert "hysteresis" in str(excinfo.value)

    # 缺键
    missing_key = dict(base)
    del missing_key["limit_down_threshold"]
    missing_path = _write("missing_key.json", missing_key)
    with pytest.raises(ValueError) as excinfo:
        load_scenario_config(missing_path)
    assert "limit_down_threshold" in str(excinfo.value)

    # K <= 0
    k_zero = _write("k_zero.json", {**base, "false_reversal_lookback_days": 0})
    with pytest.raises(ValueError, match="false_reversal_lookback_days"):
        load_scenario_config(k_zero)

    # 负数阈值
    neg_threshold = _write("neg_threshold.json", {**base, "breadth_up_threshold": -1})
    with pytest.raises(ValueError, match="breadth_up_threshold"):
        load_scenario_config(neg_threshold)

    # 非整数（JSON 浮点 / 布尔 / 字符串）
    for bad_value in (5.0, True, "5", None):
        path = _write(f"non_int_{type(bad_value).__name__}_{bad_value}.json", {
            **base, "index_ma_window": bad_value,
        })
        with pytest.raises(ValueError, match="index_ma_window"):
            load_scenario_config(path)

    # 非 str/Path 的 path
    with pytest.raises(ValueError):
        load_scenario_config(123)  # type: ignore[arg-type]


# --------------------------------------------------------------- 场景判定


def test_bull_oscillation_bear_by_ABC():
    # 10 天指数 10,10,10,10,10, 10.5,10.7,10.9,11.1,11.3 → MA5 之后 A 成立；用 K=1 配置避免 D 干扰
    cfg = ScenarioConfig(index_ma_window=5, false_reversal_lookback_days=1)
    closes = [10.0] * 5 + [10.5, 10.7, 10.9, 11.1, 11.3]
    br = _br(10, up=2000, down=5)
    out = evaluate_scenario_frame(_idx(closes), br, cfg)
    # A 成立且非首次站上 → bull
    assert out["state"].iloc[-1] == "bull"
    br2 = _br(10, up=2000, down=20)          # A&B&~C → oscillation
    assert evaluate_scenario_frame(_idx(closes), br2, cfg)["state"].iloc[-1] == "oscillation"
    br3 = _br(10, up=1000, down=20)          # 不满足 A&B → bear
    assert evaluate_scenario_frame(_idx(closes), br3, cfg)["state"].iloc[-1] == "bear"
    # 默认 config=None 与显式默认配置结果一致
    pd.testing.assert_frame_equal(
        evaluate_scenario_frame(_idx(closes), br),
        evaluate_scenario_frame(_idx(closes), br, ScenarioConfig()),
    )


def test_D_first_reclaim_after_decline_is_not_bull():
    cfg = ScenarioConfig(index_ma_window=5, false_reversal_lookback_days=5)
    # 前 5 天横盘 → 连续 6 天收盘都在 MA5 下方 → 次日(索引 11)第一次收盘站上 MA5 → D=False；再下一天仍站上 → D=True
    closes = [10.0] * 5 + [9.5, 9.0, 8.5, 8.0, 7.5, 7.0, 8.6, 8.8]
    br = _br(len(closes), up=2000, down=5)
    out = evaluate_scenario_frame(_idx(closes), br, cfg)
    first_reclaim = out.iloc[-2]
    assert bool(first_reclaim["A"]) and not bool(first_reclaim["D"])
    assert first_reclaim["state"] == "bear"        # A∧B∧C 但 D 不成立 → 熊市
    assert bool(out.iloc[-1]["A"]) and bool(out.iloc[-1]["D"])
    assert out.iloc[-1]["state"] == "bull"         # 次日继续站上 MA5 → 牛市


def test_D_resets_after_fall_back_below_ma5():
    cfg = ScenarioConfig(index_ma_window=5, false_reversal_lookback_days=5)
    closes = (
        [10.0] * 5
        + [9.5, 9.0, 8.5, 8.0, 7.5, 7.0]      # 索引 5..10：连续 6 天在 MA5 下方
        + [8.6, 8.8, 9.0]                      # 11 首次站上(D=False)；12、13 继续站上(D=True)
        + [7.0, 6.8, 6.5, 6.2, 6.0]            # 14..18：重新跌破并连续 5 天在 MA5 下方
        + [7.2]                                # 19：再次首次站上 → D=False
    )
    br = _br(len(closes), up=2000, down=5)
    out = evaluate_scenario_frame(_idx(closes), br, cfg)

    # 第一轮：站上 → D=False；站上 → D=True；继续站上 → D=True
    assert bool(out["A"].iloc[11]) and not bool(out["D"].iloc[11])
    assert out["state"].iloc[11] == "bear"
    assert bool(out["A"].iloc[12]) and bool(out["D"].iloc[12])
    assert out["state"].iloc[12] == "bull"
    assert bool(out["A"].iloc[13]) and bool(out["D"].iloc[13])
    assert out["state"].iloc[13] == "bull"

    # 跌破 MA5：A 为假（D 仍为定义值 True，但不是首次站上）
    for pos in range(14, 19):
        assert not bool(out["A"].iloc[pos])
        assert bool(out["D"].iloc[pos])
        assert out["state"].iloc[pos] == "bear"

    # 再次站上：重置为"第一次" → D=False → 即使 A∧B∧C 仍是熊市
    assert bool(out["A"].iloc[19]) and not bool(out["D"].iloc[19])
    assert out["state"].iloc[19] == "bear"


def test_insufficient_warmup():
    cfg = ScenarioConfig(index_ma_window=5, false_reversal_lookback_days=5)
    # MA5 首个有效值在索引 4；D 需要 K=5 根回看 → 首个有效 D 在索引 9
    closes = [10.0] * 5 + [10.5, 10.6, 10.7, 10.8, 10.9, 11.0]
    br = _br(len(closes), up=2000, down=5)
    out = evaluate_scenario_frame(_idx(closes), br, cfg)

    # 前 9 行（索引 0..8）一律 insufficient
    assert out["state"].iloc[:9].tolist() == ["insufficient"] * 9
    # A：索引 0..3 为 NA（MA5 未成形）；索引 4 起有定义
    assert out["A"].iloc[:4].isna().all()
    assert out["A"].iloc[4:].notna().all()
    # D：索引 0..8 为 NA（K 根回看不足）；索引 9 起有定义
    assert out["D"].iloc[:9].isna().all()
    assert out["D"].iloc[9:].notna().all()
    # 索引 4：A 有定义且为 False（close == MA5，严格大于不成立），但 D 为 NA → insufficient
    assert bool(out["A"].iloc[4]) is False
    assert out["state"].iloc[4] == "insufficient"
    # 索引 9：D=True（前一日收盘不低于 MA5，不是首次站上），A&B&C&D → bull
    assert bool(out["D"].iloc[9])
    assert out["state"].iloc[9] == "bull"

    # 只有 K 根回看不足（A 已成形）时也必须 insufficient
    cfg_k = ScenarioConfig(index_ma_window=2, false_reversal_lookback_days=4)
    closes_k = [10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6]
    out_k = evaluate_scenario_frame(_idx(closes_k), _br(len(closes_k)), cfg_k)
    # D 首个有效索引 = K + ma_window - 1 = 5；索引 4 的 A 已定义但 D 为 NA
    assert bool(out_k["A"].iloc[4]) is True
    assert pd.isna(out_k["D"].iloc[4])
    assert out_k["state"].iloc[4] == "insufficient"
    assert out_k["state"].iloc[5] == "bull"


def test_threshold_boundaries():
    cfg = ScenarioConfig(
        index_ma_window=3,
        breadth_up_threshold=1800,
        limit_down_threshold=15,
        false_reversal_lookback_days=1,
    )
    closes = [10.0, 10.0, 10.0, 10.5, 10.6]
    idx = _idx(closes)

    # A 边界：索引 2 处 close == MA3=10 → 严格大于不成立（索引 2 的 D 仍为 NA → insufficient）
    out_flat = evaluate_scenario_frame(_idx([10.0] * 5), _br(5, up=2000, down=0), cfg)
    assert bool(out_flat["A"].iloc[2]) is False
    assert out_flat["state"].iloc[2] == "insufficient"
    # 索引 3 起 D 有定义；close == MA3=10 → A 为假 → bear
    assert bool(out_flat["A"].iloc[3]) is False
    assert bool(out_flat["D"].iloc[3]) is True
    assert out_flat["state"].iloc[3] == "bear"

    # B 边界：up_count == 1800 成立；1799 不成立
    assert evaluate_scenario_frame(idx, _br(5, up=1800, down=14), cfg)["state"].iloc[-1] == "bull"
    assert evaluate_scenario_frame(idx, _br(5, up=1799, down=14), cfg)["state"].iloc[-1] == "bear"

    # C 边界：limit_down_count == 14 < 15 成立；== 15 不成立 → 落入震荡市
    assert evaluate_scenario_frame(idx, _br(5, up=1800, down=14), cfg)["state"].iloc[-1] == "bull"
    assert evaluate_scenario_frame(idx, _br(5, up=1800, down=15), cfg)["state"].iloc[-1] == "oscillation"

    # 不满足 A 时，无论 B/C 如何都是熊市
    out_no_a = evaluate_scenario_frame(_idx([10.0] * 5), _br(5, up=2000, down=0), cfg)
    assert out_no_a["state"].iloc[-1] == "bear"

    # B 边界逐日：索引 3 起 A 成立
    br_mixed = _br(5, up=[1000, 1000, 1000, 1800, 1799], down=[0, 0, 0, 0, 0])
    out_mixed = evaluate_scenario_frame(idx, br_mixed, cfg)
    assert list(out_mixed["B"]) == [False, False, False, True, False]
    assert out_mixed["state"].iloc[3] == "bull"
    assert out_mixed["state"].iloc[4] == "bear"


# --------------------------------------------------------------- 输入校验


def test_missing_breadth_date_raises():
    idx = _idx([10.0] * 6)
    br = _br(6)
    missing_date = pd.Timestamp("2024-01-04")
    br_short = br.loc[br["date"] != missing_date].reset_index(drop=True)

    with pytest.raises(ValueError) as excinfo:
        evaluate_scenario_frame(idx, br_short)
    message = str(excinfo.value)
    assert "2024-01-04" in message
    assert "breadth" in message.lower()

    # 缺多天时点名第一个缺失日期
    br_shorter = br.iloc[[0, 1, 4, 5]].reset_index(drop=True)
    with pytest.raises(ValueError) as excinfo:
        evaluate_scenario_frame(idx, br_shorter)
    assert "2024-01-04" in str(excinfo.value)


def test_extra_breadth_dates_ignored_and_string_dates_normalized():
    cfg = ScenarioConfig(index_ma_window=3, false_reversal_lookback_days=1)
    dates = pd.bdate_range(DAY0, periods=6)
    closes = [10.0, 10.0, 10.0, 10.5, 10.6, 10.7]
    idx = pd.DataFrame({
        "volume": [1] * 6,
        "market_close": closes,
        "date": dates.strftime("%Y-%m-%d"),
    })
    br = _br(6)
    before = pd.DataFrame({
        "date": pd.bdate_range("2023-12-25", periods=5),
        "up_count": 0,
        "limit_down_count": 99,
    })
    after = pd.DataFrame({
        "date": pd.bdate_range("2024-02-01", periods=3),
        "up_count": 0,
        "limit_down_count": 99,
    })
    br_extra = pd.concat([before, br, after], ignore_index=True)

    out_plain = evaluate_scenario_frame(idx, br, cfg)
    out_extra = evaluate_scenario_frame(idx, br_extra, cfg)
    pd.testing.assert_frame_equal(out_plain, out_extra)

    assert list(out_plain.columns) == ["date", "A", "B", "C", "D", "state"]
    assert out_plain["date"].dtype == "datetime64[ns]"
    assert out_plain["date"].tolist() == list(dates)
    for col in ("A", "B", "C", "D"):
        assert out_plain[col].dtype == "boolean"
    assert out_plain["state"].dtype == "str"
    assert set(out_plain["state"]) <= set(SCENARIOS)
    assert out_plain["state"].iloc[-1] == "bull"


def test_input_frames_are_not_mutated_and_order_preserved():
    cfg = ScenarioConfig(index_ma_window=3, false_reversal_lookback_days=1)
    idx = _idx([10.0, 10.0, 10.0, 10.5, 10.6])
    idx_original = idx.copy(deep=True)
    br = _br(5)
    br_original = br.copy(deep=True)
    out = evaluate_scenario_frame(idx, br, cfg)
    pd.testing.assert_frame_equal(idx, idx_original)
    pd.testing.assert_frame_equal(br, br_original)
    assert out["date"].tolist() == idx["date"].tolist()
    assert isinstance(out.index, pd.RangeIndex)
    assert list(out.index) == list(range(len(idx)))


def test_invalid_frames_raise_valueerror():
    cfg = ScenarioConfig(index_ma_window=3, false_reversal_lookback_days=1)
    idx = _idx([10.0, 10.1, 10.2, 10.3])
    br = _br(4)

    # 非 DataFrame
    with pytest.raises(ValueError):
        evaluate_scenario_frame([1, 2], br, cfg)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        evaluate_scenario_frame(idx, "not a frame", cfg)  # type: ignore[arg-type]
    # 非 ScenarioConfig 的 config
    with pytest.raises(ValueError):
        evaluate_scenario_frame(idx, br, {"index_ma_window": 3})  # type: ignore[arg-type]

    # 空帧
    empty_idx = pd.DataFrame({"date": pd.Series([], dtype="datetime64[ns]"), "market_close": pd.Series([], dtype="float64")})
    with pytest.raises(ValueError, match="index"):
        evaluate_scenario_frame(empty_idx, br, cfg)
    empty_br = pd.DataFrame({
        "date": pd.Series([], dtype="datetime64[ns]"),
        "up_count": pd.Series([], dtype="int64"),
        "limit_down_count": pd.Series([], dtype="int64"),
    })
    with pytest.raises(ValueError, match="breadth"):
        evaluate_scenario_frame(idx, empty_br, cfg)

    # 缺列
    with pytest.raises(ValueError, match="market_close"):
        evaluate_scenario_frame(idx.drop(columns=["market_close"]), br, cfg)
    with pytest.raises(ValueError, match="date"):
        evaluate_scenario_frame(idx.drop(columns=["date"]), br, cfg)
    with pytest.raises(ValueError, match="up_count"):
        evaluate_scenario_frame(idx, br.drop(columns=["up_count"]), cfg)
    with pytest.raises(ValueError, match="limit_down_count"):
        evaluate_scenario_frame(idx, br.drop(columns=["limit_down_count"]), cfg)
    # total 不是必需列
    evaluate_scenario_frame(idx, br.drop(columns=["total"]), cfg)

    # index date 重复 / 非单调
    dup_idx = pd.concat([idx, idx.iloc[[1]]], ignore_index=True)
    with pytest.raises(ValueError, match="重复"):
        evaluate_scenario_frame(dup_idx, br, cfg)
    rev_idx = idx.iloc[::-1].reset_index(drop=True)
    with pytest.raises(ValueError) as excinfo:
        evaluate_scenario_frame(rev_idx, br, cfg)
    assert "date" in str(excinfo.value)

    # breadth date 重复 / 非单调
    dup_br = pd.concat([br, br.iloc[[1]]], ignore_index=True)
    with pytest.raises(ValueError, match="重复"):
        evaluate_scenario_frame(idx, dup_br, cfg)
    rev_br = br.iloc[::-1].reset_index(drop=True)
    with pytest.raises(ValueError) as excinfo:
        evaluate_scenario_frame(idx, rev_br, cfg)
    assert "date" in str(excinfo.value)

    # 非法日期
    bad_date_idx = idx.copy()
    bad_date_idx["date"] = ["2024-01-02", "oops", "2024-01-04", "2024-01-05"]
    with pytest.raises(ValueError, match="date"):
        evaluate_scenario_frame(bad_date_idx, br, cfg)

    # index.market_close 缺失 / 非数值
    nan_close = idx.copy()
    nan_close.loc[2, "market_close"] = float("nan")
    with pytest.raises(ValueError, match="market_close"):
        evaluate_scenario_frame(nan_close, br, cfg)
    nan_close.loc[2, "market_close"] = float("inf")
    with pytest.raises(ValueError, match="market_close"):
        evaluate_scenario_frame(nan_close, br, cfg)
    str_close = idx.astype({"market_close": "str"})
    with pytest.raises(ValueError, match="market_close"):
        evaluate_scenario_frame(str_close, br, cfg)

    # breadth 计数列：NaN / 非整数 / 非数值 / 布尔
    nan_up = br.copy()
    nan_up["up_count"] = nan_up["up_count"].astype("float64")
    nan_up.loc[1, "up_count"] = float("nan")
    with pytest.raises(ValueError) as excinfo:
        evaluate_scenario_frame(idx, nan_up, cfg)
    assert "up_count" in str(excinfo.value)

    nan_down = br.copy()
    nan_down["limit_down_count"] = nan_down["limit_down_count"].astype("float64")
    nan_down.loc[0, "limit_down_count"] = float("nan")
    with pytest.raises(ValueError) as excinfo:
        evaluate_scenario_frame(idx, nan_down, cfg)
    assert "limit_down_count" in str(excinfo.value)

    frac_br = br.copy()
    frac_br["up_count"] = frac_br["up_count"].astype("float64")
    frac_br.loc[3, "up_count"] = 12.5
    with pytest.raises(ValueError, match="up_count"):
        evaluate_scenario_frame(idx, frac_br, cfg)

    str_br = br.copy()
    str_br["up_count"] = str_br["up_count"].astype("str")
    with pytest.raises(ValueError, match="up_count"):
        evaluate_scenario_frame(idx, str_br, cfg)

    bool_br = br.copy()
    bool_br["up_count"] = [True, False, True, False]
    with pytest.raises(ValueError, match="up_count"):
        evaluate_scenario_frame(idx, bool_br, cfg)


def test_no_lookahead():
    cfg = ScenarioConfig(index_ma_window=3, false_reversal_lookback_days=2)
    closes = [
        10.0, 10.1, 10.2, 9.8, 9.6, 9.5, 9.7, 9.9,
        10.0, 10.2, 10.4, 10.6, 10.8, 11.0, 11.2,
    ]
    n = len(closes)
    br = _br(n, up=2000, down=5)
    out_before = evaluate_scenario_frame(_idx(closes), br, cfg)

    # 只改动未来行（索引 10..14），前面 0..9 行必须完全不变
    future_changed = closes[:10] + [5.0, 5.0, 5.0, 5.0, 5.0]
    out_after = evaluate_scenario_frame(_idx(future_changed), br, cfg)
    pd.testing.assert_frame_equal(
        out_before.iloc[:10].reset_index(drop=True),
        out_after.iloc[:10].reset_index(drop=True),
    )
    # 仅改最后一行（大幅跌破 MA → A 转假），前面 0..n-2 行不变
    last_changed = closes[:-1] + [5.0]
    out_last = evaluate_scenario_frame(_idx(last_changed), br, cfg)
    pd.testing.assert_frame_equal(
        out_before.iloc[:-1].reset_index(drop=True),
        out_last.iloc[:-1].reset_index(drop=True),
    )
    # 历史行确实会影响未来：最后一行状态发生变化
    assert not out_before.equals(out_after)
    assert not out_before.equals(out_last)
