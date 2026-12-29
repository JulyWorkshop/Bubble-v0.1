# Task 1 报告：场景状态机 `bubble/scenario.py` + `config/scenario_rules.json`

日期：2026-12-21（Bubble 阶段 2 / Task 1）

## 1. 实现内容

### 新建文件
- `config/scenario_rules.json`：四个数值口径键，与 dataclass 默认值一致：
  `index_ma_window=5`、`breadth_up_threshold=1800`、`limit_down_threshold=15`、
  `false_reversal_lookback_days=5`。
- `bubble/scenario.py`：
  - 常量：`PROJECT_ROOT`、`DEFAULT_SCENARIO_CONFIG_PATH = PROJECT_ROOT / "config" / "scenario_rules.json"`、
    `SCENARIOS = ("bull", "oscillation", "bear", "insufficient")`、`SCENARIO_CONFIG_KEYS`。
  - `@dataclass(frozen=True) class ScenarioConfig`（`__post_init__` 校验）：
    `index_ma_window` / `false_reversal_lookback_days` 必须为 `int` 且 `>= 1`；
    `breadth_up_threshold` / `limit_down_threshold` 必须为 `int` 且 `>= 0`；
    `bool`/浮点/字符串一律 `ValueError` 并点名键。
  - `load_scenario_config(path=None)`：默认读 `DEFAULT_SCENARIO_CONFIG_PATH`；
    支持 `str`/`Path`；按 `utf-8-sig` 读取（兼容 BOM）；要求 JSON 对象且恰含四个键；
    文件缺失、无法读取、非法 JSON、非对象、未知键、缺键、非法值均 `ValueError`
    并点名路径与键。
  - `evaluate_scenario_frame(index, breadth, config=None)`：
    - `config=None` → `ScenarioConfig()`；非 `ScenarioConfig` → `ValueError`。
    - 校验 `index` 需 `date, market_close`；`breadth` 需 `date, up_count, limit_down_count`
      （`total` 及其他额外列忽略）；非 `DataFrame`、空帧、缺列均 `ValueError`。
    - 两帧 `date` 规范化到无时区 `datetime64[ns]`，拒绝非法日期/NaT/重复/非升序（点名）；
      `market_close` 必须为有限数值（NaN/inf/非数值 → `ValueError` 点名首个问题日期）；
      广度两计数列必须为数值 dtype、非空、有限且为整数值（NaN、非整浮点、字符串、布尔 →
      `ValueError` 点名列与首个问题日期）。
    - `index` 每个交易日在 `breadth` 必须有行，否则 `ValueError` 点名第一个缺失日期
      （`YYYY-MM-DD`）；`breadth` 多出的日期忽略。
    - 判定（不含 `total`，不改 `signal.ALLOWED_COLUMNS`）：
      - `ma = market_close.rolling(index_ma_window, min_periods=index_ma_window).mean()`；
      - `A = market_close > ma`（严格大于；MA 未成形 → `pd.NA`）；
      - `B = up_count >= breadth_up_threshold`；
      - `C = limit_down_count < limit_down_threshold`；
      - `first_reclaim[i] = A[i] and all(close[i-j] < ma[i-j] for j in 1..K)`（严格低于）；
      - `D[i] = pd.NA` 当 `i < K + index_ma_window - 1`，否则 `D = ~first_reclaim`；
      - `state`：任一 `A/B/C/D` 为 NA → `"insufficient"`；`A&B&C&D` → `"bull"`；
        `A&B&~C` → `"oscillation"`；其余 → `"bear"`。
    - 返回与 `index` 同序的新帧，列固定 `date, A, B, C, D, state`：`date` 为
      `datetime64[ns]`，`A/B/C/D` 为 pandas 可空 `"boolean"` dtype（不足行为 `pd.NA`），
      `state` 为 `str` dtype；不修改输入帧。
- `tests/test_scenario.py`：14 项离线测试，覆盖 brief 要求的全部用例并另加边界/校验用例。

### 测试清单（14 项）
1. `test_module_constants` — 常量与默认配置路径存在。
2. `test_default_config_file_matches_dataclass_defaults` — 默认 JSON 可加载且等于默认 dataclass；frozen 不可变。
3. `test_load_scenario_config_custom_values_and_bom` — 自定义值、UTF-8 BOM、`str` 路径。
4. `test_config_validation` — `ScenarioConfig` 的 `W<=0`/`K<=0`/负阈值/非 int（bool/float/str）；文件缺失、非 JSON、非对象、未知键、缺键、JSON 浮点/布尔/字符串/None、非法 path。
5. `test_bull_oscillation_bear_by_ABC` — brief 原用例（bull / oscillation / bear + `config=None` 等价于默认配置）。
6. `test_D_first_reclaim_after_decline_is_not_bull` — brief 原用例（首次站上 D=False → bear；次日 D=True → bull）。
7. `test_D_resets_after_fall_back_below_ma5` — 站上→站上 D=True；跌破期间 A=False/D=True；再次站上重置 D=False。
8. `test_insufficient_warmup` — 前 `ma_window-1` 行 A=NA、D 回看不足行 D=NA 均 `insufficient`；A 已成形但 D 不足时仍 `insufficient`。
9. `test_threshold_boundaries` — A 严格大于边界；B `1800/1799`；C `14/15`；不满足 A 恒 bear；逐日 B 边界。
10. `test_missing_breadth_date_raises` — 缺广度日期报错并点名首个缺失日期（含缺多天）。
11. `test_extra_breadth_dates_ignored_and_string_dates_normalized` — 多出广度日期忽略；字符串日期规范化；列顺序/各列 dtype。
12. `test_input_frames_are_not_mutated_and_order_preserved` — 输入不被修改；输出与 index 同序、RangeIndex。
13. `test_invalid_frames_raise_valueerror` — 非 DataFrame/错误 config、空帧、缺列、`total` 可缺、date 重复/逆序/非法、`market_close` NaN/inf/非数值、广度计数 NaN/非整数/字符串/布尔。
14. `test_no_lookahead` — 改动未来行不影响前面行；历史确实影响未来。

## 2. 测试与结果

- 聚焦：`python -m pytest -q -W error tests/test_scenario.py` → **14 passed**（无告警）。
- 全量：`python -m pytest -q -W error tests` → **570 passed**（556 既有 + 14 新增，输出无告警/无跳过）。
- 未改动任何既有模块或既有测试。
- 另用临时脚本（不入库）验证了：非默认索引、`datetime64[s]` 输入、单行全不足、大窗口/大 K 全 `insufficient`、零阈值（C 恒 False → oscillation）、`ScenarioConfig` 可哈希。

## 3. TDD Evidence

### RED（实现前）
命令：
```
python -m pytest -q tests/test_scenario.py
```
输出（节选）：
```
=================================== ERRORS ====================================
___________________ ERROR collecting tests/test_scenario.py ___________________
ImportError while importing test module 'C:\Users\July Workshop\Desktop\Target\Bubble V0.1\tests\test_scenario.py'.
...
tests\test_scenario.py:12: in <module>
    from bubble.scenario import (
E   ModuleNotFoundError: No module named 'bubble.scenario'
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 1.02s
```

### GREEN（实现后）
聚焦命令：
```
python -m pytest -q -W error tests/test_scenario.py
```
输出：
```
..............                                                           [100%]
14 passed in 1.47s
```
全量命令：
```
python -m pytest -q -W error tests
```
输出（节选）：
```
........................................................................ [ 12%]
...
..................................................................       [100%]
570 passed in 11.63s
```

### 过程中的中间失败（如实记录）
1. 首次 GREEN 运行有 9 项失败，原因：实现中 D 的“前 K 行是否全部低于 MA”前缀和切片
   `below_prefix[K:] - below_prefix[:-K]` 长度多 1（应为 `below_prefix[K:n] - below_prefix[:n-K]`），
   报 `could not broadcast input array from shape (14,) into shape (13,)`。已修正切片，属实现错误。
2. 修正后有 2 项失败，均为**测试预期写错**（非实现问题）：
   - `test_threshold_boundaries`：`K=1, W=3` 时索引 2 的 D 仍为 NA（首个有效 D 在索引 3），
     故索引 2 应为 `insufficient` 而非 `bear`；已改为校验索引 2 的 A=False/state=insufficient，
     索引 3 的 A=False/D=True/state=bear。
   - `test_no_lookahead`：把末行改成 99.0 仍为 `bull`（A 真、D 真），改用 5.0 使末行 A 转假才观测到状态变化。

## 4. Files changed

- 新增 `config/scenario_rules.json`
- 新增 `bubble/scenario.py`
- 新增 `tests/test_scenario.py`
- 新增 `docs/superpowers/plans/phase2-briefs/task-1-report.md`（本报告）

未修改任何既有文件；未执行 git 操作。

## 5. 自审发现 / 备注

- **口径一致性**：`D` 的“此前连续 K 日收盘在 MA 下方”严格为 `close < ma`（不等于）；首次站上当且仅当
  `A=True`（`close > ma`）；`D` 首个有效索引为 `K + index_ma_window - 1`，与 brief 公式一致。
  `A=False` 时 `first_reclaim=False` → 已越过预热期的 `D=True`；预热/回看不足的 `D=pd.NA`。
- **无未来函数**：MA 用后向滚动窗口，D 只用 `i-K..i` 行；有 `test_no_lookahead` 覆盖。
- **输入严格度**：`market_close` 与广度计数列对 NaN/inf/非数值/非整数一律显式 `ValueError`（点名列与
  首个问题日期），符合“不静默吞 NaN”的项目约定；`total` 不参与计算也不要求存在。
- **广度日期约束**：按控制器口径，`breadth` 也要求唯一且升序（即便只按日期查表）；额外日期忽略。
- **JSON 键策略**：`load_scenario_config` 要求四键齐全（缺键也 `ValueError` 点名）；严格区分 int 与
  JSON 浮点（`5.0` 被拒）。若后续任务需要“部分键覆盖默认值”的配置文件，可再议，但当前主配置
  `config/scenario_rules.json` 四键齐全，Task 6 的用法不受影响。
- **对后续任务的接口提示**：`evaluate_scenario_frame` 返回可空 `boolean` 的 `A/B/C/D`，写事件 JSON 时
  需将 `pd.NA` 转为 `None`；`state` 为 pandas 3 默认 `str` dtype（值为 Python `str`）。
- 未发现遗留告警或与其他模块的耦合；模块纯计算、无 I/O（除配置读取）、无网络依赖。
