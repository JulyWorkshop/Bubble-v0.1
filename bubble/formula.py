"""公式结构化 schema、口径默认值、契约校验与七字段映射（Task 1–5）。

本层只做**结构定义与校验**：把 JSON 公式实例解析成不可变的 ``Formula``，
不解析规则表达式、不生成信号、不抓取数据。第一版回测引擎的七个模块不受影响。

顶层键
------
``FORMULA_FIELDS`` 严格为五个中文名（逐字、顺序固定）：
开仓前提、买入条件、止损条件、平仓条件、止盈条件。

另有一组**元信息**键，不进入 ``FORMULA_FIELDS``（ledger 裁定 A）：

- ``entry_timing``：必填，仅 ``收盘``（枚举取自 ``stage.TIMINGS``；Stage 4
  收盘成交迁移后旧成交时点值已删除）。
- ``signal_depends_on_close``：**必填** bool，显式声明信号是否依赖当日收盘价
  （ledger 裁定 E）；省略不得静默当作 False，否则后续防未来函数校验可被绕过。
- ``calibration``：口径覆盖字典，默认 ``{}``；Task 2 起由 ``resolve_calibration``
  补全为完整口径后写入 ``Formula.calibration``。
- ``data_dependencies``：数据依赖名列表，默认 ``[]``；Task 3 起逐字校验
  三项外部依赖必须声明，不许藏在规则文字里。

多余顶层键一律拒绝，避免新字段悄悄绕过校验。五字段除类型外还须含非空规则内容
（裁定 P）：``""`` / ``{}`` / ``[]`` 与全空的等价嵌套结构由 ``_check_formula_value``
递归检查并点名报错，落实规范文档「不得为空」的承诺。返回的 ``Formula`` 对五字段与
元信息容器做深拷贝，调用方事后改写入参不会改变已校验的结果。

口径默认值（Task 2）
--------------------
``DEFAULT_CALIBRATION`` 固化 spec「实现者默认决定」1–4 与规则第 3 条的 7 项：

=========================  ======================================================
键                          默认决定
=========================  ======================================================
``index_code``             大盘用上证指数 ``sh000001``
``breadth_up_threshold``   全市场上涨家数 ``1800``（熟练放宽值 1700 不写入第一版）
``amplitude_lookback``     止盈振幅取买入日前 ``7`` 个交易日
``volume_spike_multiple``  剔除成交量大于近 7 日成交量中位数 ``1.5`` 倍的放量日
``amplitude_stat``         剩余日振幅 ``"median"`` 中位数作挂单基准
``limit_down_threshold``   自然跌停家数 ``15``（排除 ST）
``ma30_lookback``          ``MA30[t] > MA30[t-5]`` 的 ``5`` 日回看
=========================  ======================================================

``amplitude_stat`` 另允许 ``"min"``（最低值作保守基准）。默认值只能通过
``calibration`` 中**显式给出的键**覆盖；未知键、负数阈值、非数字一律报错，
不许静默改动，也不得为改善结果调低阈值。均线、振幅口径默认使用前复权价格。

裁定 F（Fix round 1）：``DEFAULT_CALIBRATION`` 保持 brief 指定的 ``dict``，但
唯一默认源是模块私有冻结快照 ``_CALIBRATION_SPEC``（``MappingProxyType``）；
``resolve_calibration`` 从快照取默认，``validate_calibration`` 与 ``_check_calibration_spec``
比对公开常量与快照，使"直接改写可变常量"被显式报错而非静默改变全部加载口径。

裁定 G（Fix round 1）：``Formula.calibration`` 保持 ``dict``、不递归冻结；
构造后容器仍可变属已知边界，下游使用前复校由 Task 3/4/5 的 dispatch 承接
（Task 3 的两个 ``check_*`` 已落实，裁定 J），本层只保证**加载瞬间**是完整、
合法、独立的口径副本。

契约声明与数据依赖（Task 3 / Stage 4 修订）
------------------------------------------
``check_future_function(formula, entry_timing)``：Stage 4 收盘成交口径下，
``收盘`` 表示 T 日收盘后评估、按当日收盘价成交（A 股盘后固定价格交易），
因此 ``signal_depends_on_close=True`` + ``收盘`` **合法**，不再报"回退次日
开盘"；该函数仍校验 timing 仅 ``收盘``、且 ``signal_depends_on_close`` 为
显式 bool（保留防误用）。timing 枚举逐字取自 ``stage.TIMINGS``。

``check_dependencies(formula)``：``EXISTING_DEPENDENCIES``（当前已有四项）与
``EXTERNAL_DEPENDENCIES``（外部三项）分开列出；裁定 K 要求 ``data_dependencies``
**逐字且恰好**声明两组拼接的 7 项白名单——无缺失、无多余名称、无重复，
外部依赖不许藏在规则文字里或用含糊文字替代。违规即点名报错（缺外部依赖时
仍逐项点名具体外部依赖名）。本层只校验声明，不实现上涨家数/跌停家数/
分时振幅的数据抓取，也不生成信号。裁定 O：当前白名单为尾盘绝技专用，
新增策略须先扩充/参数化常量再加载；7 项逐字取自尾盘绝技 spec，不是全局模板的
通用依赖清单（详见 ``check_dependencies`` docstring 与规范文档 §4）。

裁定 A/I/J：``entry_timing`` 为必填元信息，``validate_formula`` 构造 ``Formula``
后依次以 ``formula.entry_timing`` 调用两函数；两个 ``check_*`` 在读取
``Formula.calibration`` 前先 ``validate_calibration`` 复校（不递归冻结）。
Stage 4 起全部夹具为 ``收盘`` + ``signal_depends_on_close=True``；旧成交
时点值被拒绝。

七字段映射（Task 5）
--------------------
``FORMULA_TO_STAGE`` 把 ``FORMULA_FIELDS`` 五个中文名逐字映射到
``stage.REQUIRED_FIELDS`` 去掉 ``entry_timing`` / ``exit_timing`` 后的五个字段
（裁定 B）：开仓前提→open_condition、买入条件→buy_condition、
止损条件→stop_loss、平仓条件→close_condition、止盈条件→take_profit。

``to_stage_fields(formula, *, exit_timing="收盘")`` 只做**字段搬运**：
    复校口径与 timing 后补齐两个 timing 字段，按 ``REQUIRED_FIELDS`` 顺序返回恰好
    7 个键；不生成信号、不解析规则表达式（spec：回测引擎只消费 ``signal`` 列）。
读取 ``Formula.calibration`` 前先 ``validate_calibration`` 复校（裁定 G），
不递归冻结；两个 timing 均校验为 ``收盘`` 且声明标志为 bool（``exit_timing``
传 ``field="exit_timing"``，裁定 N）；``signal_depends_on_close=True`` 合法。
规范详见 ``docs/stage-formula-standard.md``。

版本记录
--------
- Task 1（2026-12-20）：结构 schema / 五项中文名 / 四类校验 / UTF-8-sig 加载；
  Fix round 1 加裁定 E 必填声明与深拷贝。
- Task 2（2026-12-20）：``DEFAULT_CALIBRATION``、``resolve_calibration``、
  ``validate_calibration``；``validate_formula`` 写入补全后的完整口径。
- Task 2 / Fix round 1（2026-12-20）：裁定 F 冻结快照唯一默认源 + 常量篡改守卫；
  裁定 G 保持 ``Formula.calibration`` 为 dict，下游复校移交 Task 3/4/5。
- Task 3（2026-12-20）：``EXISTING_DEPENDENCIES`` / ``EXTERNAL_DEPENDENCIES``
  两组常量、``check_future_function`` / ``check_dependencies``，并在
  ``validate_formula`` 构造后依次调用，加载即把关；落实裁定 A/I/J。
- Task 3 / Fix round 1（2026-12-20）：裁定 K —— ``check_dependencies`` 改为
  7 项精确白名单（无缺失、无多余名称、无重复），缺外部依赖仍逐项点名。
- Task 5（2026-12-20）：``FORMULA_TO_STAGE`` 五项映射（裁定 B）与
  ``to_stage_fields`` 七字段搬运（裁定 G 先复校口径）；新增规范文档
  ``docs/stage-formula-standard.md``。既有校验一律未放宽。
- Task 5 / Fix round 1（2026-12-20）：裁定 N —— ``check_future_function`` 增加
  ``field`` 关键字参数；``to_stage_fields`` 检查平仓时点时传
  ``field="exit_timing"``，错误消息不再谎称冲突来自 ``entry_timing``。
- 最终审查修复波（2026-12-20）：裁定 P —— ``_has_content`` / ``_check_formula_value``
  拒绝五字段空值与等价空结构，落实规范「不得为空」；裁定 O —— 本模块 docstring、
  ``check_dependencies`` docstring 与 ``docs/stage-formula-standard.md`` 标注
  「当前白名单为尾盘绝技专用，新增策略须先扩充/参数化常量再加载」。
  裁定 K 白名单与其他既有校验一律未放宽。
- Stage 4 旧路径迁移（2026-12-21）：合法 timing 只保留 ``收盘``；
  ``check_future_function`` 不再拒绝 ``signal_depends_on_close=True``（盘后
  固定价格交易）；``to_stage_fields`` 默认 ``exit_timing="收盘"``。
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from .stage import REQUIRED_FIELDS, TIMINGS

__all__ = [
    "DEFAULT_CALIBRATION",
    "EXISTING_DEPENDENCIES",
    "EXTERNAL_DEPENDENCIES",
    "FORMULA_FIELDS",
    "FORMULA_TO_STAGE",
    "Formula",
    "check_dependencies",
    "check_future_function",
    "load_formula",
    "resolve_calibration",
    "to_stage_fields",
    "validate_calibration",
    "validate_formula",
]

FORMULA_FIELDS: tuple[str, ...] = (
    "开仓前提",
    "买入条件",
    "止损条件",
    "平仓条件",
    "止盈条件",
)

_METADATA_FIELDS: tuple[str, ...] = (
    "entry_timing",
    "calibration",
    "data_dependencies",
    "signal_depends_on_close",
)
_ALLOWED_KEYS = frozenset(FORMULA_FIELDS) | frozenset(_METADATA_FIELDS)
_REQUIRED_KEYS = FORMULA_FIELDS + ("entry_timing", "signal_depends_on_close")
_FORMULA_VALUE_TYPES = (str, Mapping, list)

# 七字段映射（Task 5 / 裁定 B）：从 stage.REQUIRED_FIELDS 去掉两个 timing 字段，
# 剩下的五项按固定顺序与 FORMULA_FIELDS 逐项配对；映射本身保持 5 项，
# timing 两字段由调用方显式给，由 to_stage_fields 补齐成恰好 7 个键。
_STAGE_TIMING_FIELDS: tuple[str, ...] = ("entry_timing", "exit_timing")
_STAGE_VALUE_FIELDS: tuple[str, ...] = tuple(
    name for name in REQUIRED_FIELDS if name not in _STAGE_TIMING_FIELDS
)
FORMULA_TO_STAGE: dict[str, str] = dict(zip(FORMULA_FIELDS, _STAGE_VALUE_FIELDS))

# 口径默认值（Task 2）：7 项逐字固化，顺序即 brief Interfaces 给出的键序。
# 裁定 F：冻结快照是**唯一默认源**；公开常量保持 brief 指定的 dict，仅作只读视图，
# 任何覆盖都发生在 resolve_calibration 返回的新字典里，不许就地改写常量。
_CALIBRATION_SPEC: Mapping[str, Any] = MappingProxyType(
    {
        "index_code": "sh000001",
        "breadth_up_threshold": 1800,
        "amplitude_lookback": 7,
        "volume_spike_multiple": 1.5,
        "amplitude_stat": "median",
        "limit_down_threshold": 15,
        "ma30_lookback": 5,
    }
)

DEFAULT_CALIBRATION: dict = dict(_CALIBRATION_SPEC)

_CALIBRATION_INT_KEYS = frozenset(
    {
        "breadth_up_threshold",
        "amplitude_lookback",
        "limit_down_threshold",
        "ma30_lookback",
    }
)
_CALIBRATION_AMPLITUDE_STATS = ("median", "min")

# 数据依赖清单（Task 3）：spec「数据依赖清单」表的 7 项，逐字区分"当前已有"
# 与"外部依赖"；顺序为裁定 C 给 Task 4 公式实例采用的常量拼接顺序。
EXISTING_DEPENDENCIES: tuple[str, ...] = (
    "大盘指数日线收盘价、MA5",
    "个股日线 OHLC、MA5/10/20/30",
    "个股成交量（剔除放量日）",
    "交易日历、涨跌停阈值、ST 标识",
)
EXTERNAL_DEPENDENCIES: tuple[str, ...] = (
    "全市场每日上涨家数",
    "全市场自然跌停家数（排除 ST）",
    "个股分时数据（14:50 信号、盘中买入、精确止盈）",
)

# 外部依赖与代表性口径键的对应：口径里出现该键即意味着规则会消费这类
# 外部数据（上涨家数阈值 / 跌停家数阈值 / 止盈振幅口径与分时精确止盈相关），
# 因此必须在 data_dependencies 中逐字声明，不得藏在规则文字里。
# 该映射只用于错误提示定位口径来源；实际必填判定始终覆盖 EXTERNAL_DEPENDENCIES 全三项。
_EXTERNAL_DEPENDENCY_CALIBRATION_KEYS: Mapping[str, str] = MappingProxyType(
    {
        "全市场每日上涨家数": "breadth_up_threshold",
        "全市场自然跌停家数（排除 ST）": "limit_down_threshold",
        "个股分时数据（14:50 信号、盘中买入、精确止盈）": "amplitude_stat",
    }
)


@dataclass(frozen=True)
class Formula:
    """一份结构化公式；五字段为 ``Any``，其余为元信息。

    五字段与 ``FORMULA_FIELDS`` 同名同序，便于 ``getattr(formula, name)`` 搬运到
    ``stage`` 七字段。结构化规则值允许 str / dict / list（自然语言文本或
    结构化表达式），具体取值合法性由 ``validate_formula`` 在入口把关。
    """

    开仓前提: Any
    买入条件: Any
    止损条件: Any
    平仓条件: Any
    止盈条件: Any
    entry_timing: str
    signal_depends_on_close: bool
    calibration: dict = field(default_factory=dict)
    data_dependencies: list[str] = field(default_factory=list)


def _has_content(value: Any) -> bool:
    """判定结构化值是否含非空叶；全空的嵌套容器属"等价空结构"。

    裁定 P：仅 ``if not value`` 会漏掉 ``{"规则": []}`` 这类"看起来有键、
    实则没有内容"的漏填；故递归检查叶节点，只要存在任一非空叶即视为有内容。
    字符串按 ``strip()`` 判断（纯空白也算没写规则）；嵌套标量（数字/bool）
    只要不是 ``None`` 就算内容；嵌套容器递归汇总。
    """
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_has_content(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_content(item) for item in value)
    return value is not None


def _check_formula_value(name: str, value: Any) -> None:
    """五字段只接受 JSON 结构化值且不得为空；拒绝 None / 数字 / bool / set 等。

    裁定 P：``""`` / ``{}`` / ``[]`` 与全空的等价嵌套结构一律点名报错，
    落实规范文档「不得为空」的承诺，不让漏填整段规则的公式看起来合法。
    """
    if not isinstance(value, _FORMULA_VALUE_TYPES):
        raise ValueError(
            f"{name} 类型非法：{type(value).__name__}；应为 str / dict / list"
        )
    if not _has_content(value):
        raise ValueError(
            f"{name} 不得为空：{value!r}；五字段必须含非空规则内容"
            "（拒绝 \"\" / {} / [] 及全空的等价嵌套结构）"
        )


def _check_entry_timing(value: Any, field: str = "entry_timing") -> str:
    if not isinstance(value, str) or value not in TIMINGS:
        raise ValueError(
            f"{field} 非法值 {value!r}；只允许 {' / '.join(TIMINGS)}"
        )
    return value


def _check_calibration(value: Any) -> dict:
    if not isinstance(value, Mapping):
        raise ValueError(
            f"calibration 类型非法：{type(value).__name__}；应为 dict"
        )
    return dict(value)


def _check_dependencies(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(
            f"data_dependencies 类型非法：{type(value).__name__}；应为 list[str]"
        )
    bad = [item for item in value if not isinstance(item, str)]
    if bad:
        raise ValueError(f"data_dependencies 元素必须是 str，收到 {bad!r}")
    return list(value)


def _check_signal_flag(value: Any) -> bool:
    # bool 是 int 子类，故 isinstance 检查本身已排除 0/1 这类隐式布尔。
    if not isinstance(value, bool):
        raise ValueError(
            "signal_depends_on_close 类型非法："
            f"{type(value).__name__}；应为 bool"
        )
    return value


def _check_calibration_value(key: str, value: Any) -> None:
    """单个口径键的取值域；负数阈值/非数字/非法枚举一律点名报错。

    bool 是 int 子类，显式排除，避免 ``True`` 被当成 1 日 / 1 家。
    """
    if key == "index_code":
        if not isinstance(value, str) or not value:
            raise ValueError(
                f"calibration.{key} 非法：{value!r}；应为非空 str（默认 sh000001）"
            )
    elif key == "amplitude_stat":
        if not isinstance(value, str) or value not in _CALIBRATION_AMPLITUDE_STATS:
            raise ValueError(
                f"calibration.{key} 非法：{value!r}；只允许 "
                f"{' / '.join(_CALIBRATION_AMPLITUDE_STATS)}"
            )
    elif key in _CALIBRATION_INT_KEYS:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(
                f"calibration.{key} 非法：{value!r}；应为正整数"
                "（不接受负数 / 非数字 / bool）"
            )
    elif key == "volume_spike_multiple":
        # 倍数允许 int / float（默认 1.5）；NaN / inf 不是有效口径。
        finite = False
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                finite = math.isfinite(value)
            except OverflowError:  # 超大 int 转 float 会溢出
                finite = False
        if not finite or value <= 0:
            raise ValueError(
                f"calibration.{key} 非法：{value!r}；应为有限正数"
                "（不接受负数 / 非数字 / NaN / inf / bool）"
            )
    else:  # 防御：validate_calibration 已先拒未知键，此处不应到达。
        raise ValueError(f"未知口径键：{key!r}")


def _check_calibration_spec() -> None:
    """裁定 F 守卫：公开常量必须与冻结快照逐项一致，就地改写即显式报错。

    常量是 ``dict``（brief 指定），无法在类型层面阻止 ``DEFAULT_CALIBRATION[k] = v``；
    故在每次校验/补全入口比对键序与取值，使"直接改可变常量"被拒绝而非静默生效。
    """
    if (
        tuple(DEFAULT_CALIBRATION) != tuple(_CALIBRATION_SPEC)
        or dict(DEFAULT_CALIBRATION) != dict(_CALIBRATION_SPEC)
    ):
        raise ValueError(
            "DEFAULT_CALIBRATION 被直接改写，与冻结快照 _CALIBRATION_SPEC 不一致："
            f"当前 {DEFAULT_CALIBRATION!r}，规范 {dict(_CALIBRATION_SPEC)!r}；"
            "默认值改动必须通过 calibration 显式覆盖"
        )


def validate_calibration(cal: Mapping[str, Any]) -> None:
    """逐键校验口径字典；不合规抛 ``ValueError``，绝不静默忽略。

    裁定 F：先与 ``_CALIBRATION_SPEC`` 比对公开常量，再按快照键集拒未知键；
    只校验 ``cal`` 里出现的键，故可直接用于**部分覆盖**；完整性由
    ``resolve_calibration`` 保证。未知键一律拒绝，避免新口径悄悄绕过校验。

    Raises:
        ValueError: 常量被就地改写、非 Mapping 输入、未知口径键、取值类型/范围非法。
    """
    _check_calibration_spec()
    if not isinstance(cal, Mapping):
        raise ValueError(
            f"calibration 必须是 Mapping，收到 {type(cal).__name__}"
        )
    unknown = [repr(key) for key in cal if key not in _CALIBRATION_SPEC]
    if unknown:
        raise ValueError(
            f"未知口径键（未知键）：{unknown}；允许 {list(_CALIBRATION_SPEC)}"
        )
    for key, value in cal.items():
        _check_calibration_value(key, value)


def resolve_calibration(override: dict | None) -> dict:
    """以冻结快照的 7 项默认口径为底，仅用 ``override`` 显式给出的键覆盖。

    裁定 F：默认值只从 ``_CALIBRATION_SPEC`` 取，绝不读被就地改写过的
    ``DEFAULT_CALIBRATION``；入口先做快照一致性守卫，故 ``None`` 分支同样能
    查出对公开常量的直接改写。返回值是**完整且独立**的新字典，与快照、公开
    常量、入参均不共享引用。覆盖前先逐键把关，未知键/负数阈值/非数字不得
    静默生效；合并后再对完整口径校验一次。``None`` 与 ``{}`` 均返回纯默认值。

    Raises:
        ValueError: 常量被就地改写、覆盖不是 Mapping/None、含未知键/非法取值。
    """
    _check_calibration_spec()
    if override is None:
        return deepcopy(dict(_CALIBRATION_SPEC))
    if not isinstance(override, Mapping):
        raise ValueError(
            f"calibration 覆盖必须是 dict / Mapping / None，"
            f"收到 {type(override).__name__}"
        )
    validate_calibration(override)
    resolved = deepcopy(dict(_CALIBRATION_SPEC))
    resolved.update(deepcopy(dict(override)))
    validate_calibration(resolved)
    return resolved


def check_future_function(
    formula: Formula, entry_timing: str, *, field: str = "entry_timing"
) -> None:
    """成交时点与声明契约校验（Stage 4：收盘成交合法，不再有隔夜/回退时点）。

    裁定 J / G：先 ``validate_calibration(formula.calibration)`` 复校口径，
    再读取任何 ``Formula`` 元信息；不复校就使用事后被改写的口径会绕过口径把关。
    ``Formula.calibration`` 保持 dict（不递归冻结），故每次消费前都复校。

    规则（设计 §4.2 / §12.3.1，用户 2026-12-21 21:25 决定）：T 日收盘后
    评估并允许按 T 日收盘价成交（A 股盘后固定价格交易），故
    ``signal_depends_on_close=True`` + ``收盘`` **合法**，不再报未来函数冲突、
    不再提示回退其他时点。函数仍校验 timing 仅为 ``收盘``、且
    ``signal_depends_on_close`` 是显式 bool（保留防误用）。

    ``field``（裁定 N）指定被检查的 timing 字段名，仅用于错误消息点名实际冲突
    的字段：默认 ``entry_timing``；检查 ``exit_timing`` 时传
    ``field="exit_timing"``，消息不得谎称 ``entry_timing``。

    Raises:
        ValueError: 口径被事后改写、``field`` 对应 timing 不在枚举内、
            或声明标志非 bool。
    """
    # 裁定 J：读取 Formula.calibration 前先复校（validate_calibration 本身即读取）。
    validate_calibration(formula.calibration)
    _check_entry_timing(entry_timing, field)
    # 声明标志仍须显式 bool（防误用）；True + 收盘 合法，不再与成交时点冲突。
    _check_signal_flag(formula.signal_depends_on_close)


def check_dependencies(formula: Formula) -> None:
    """外部数据依赖声明契约：外部依赖不许藏在规则文字里。

    裁定 J / G：同 ``check_future_function``，先复校 ``formula.calibration``
    再读取；口径键 ``breadth_up_threshold`` / ``limit_down_threshold`` /
    ``amplitude_stat`` 对应三类外部数据，出现在完整口径里即说明规则需要它们。
    裁定 K：``data_dependencies`` 必须**逐字且恰好**声明
    ``EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES`` 的 7 项白名单——无缺失、
    无多余（未知）名称、无重复；两类依赖仍分开点名，便于定位。

    裁定 O：**当前白名单为尾盘绝技专用，新增策略须先扩充/参数化常量再加载**。
    这 7 项逐字取自尾盘绝技 spec 的依赖表，并非全局策略模板的通用清单；
    第二个策略若需要别的数据名，须先扩充/参数化 ``EXISTING_DEPENDENCIES`` /
    ``EXTERNAL_DEPENDENCIES`` 常量（及其口径键映射），否则会被"未知名称"或
    "缺少外部数据依赖声明"拦下；不得虚报本策略不需要的三项外部依赖。
    本函数只校验声明，不抓取任何数据、不生成信号。

    Raises:
        ValueError: 口径被事后改写、依赖清单类型非法、缺任一已有/外部依赖、
            混入未知名称或重复声明；消息逐项点名，且缺外部依赖时仍以
            ``缺少外部数据依赖声明`` 点名具体外部依赖名。
    """
    # 裁定 J：复校后才读取口径（判定哪些外部数据被口径隐含需要）。
    validate_calibration(formula.calibration)
    declared = formula.data_dependencies
    if not isinstance(declared, (list, tuple)) or any(
        not isinstance(item, str) for item in declared
    ):
        raise ValueError(
            f"data_dependencies 类型非法：{type(declared).__name__}；应为 list[str]"
        )
    implied = {
        name: key
        for name, key in _EXTERNAL_DEPENDENCY_CALIBRATION_KEYS.items()
        if key in formula.calibration
    }
    whitelist = EXISTING_DEPENDENCIES + EXTERNAL_DEPENDENCIES
    missing_external = [name for name in EXTERNAL_DEPENDENCIES if name not in declared]
    missing_existing = [name for name in EXISTING_DEPENDENCIES if name not in declared]
    unknown = [name for name in declared if name not in whitelist]
    duplicates = [
        name for name in dict.fromkeys(declared) if list(declared).count(name) > 1
    ]

    problems: list[str] = []
    if missing_external:
        named = [
            f"{name}（口径键 calibration.{implied[name]}）"
            if name in implied
            else name
            for name in missing_external
        ]
        # 逐字点名缺失的外部依赖名，保持 brief 用例语义不变。
        problems.append(f"缺少外部数据依赖声明：{named}；外部依赖不许藏在规则文字里")
    if missing_existing:
        problems.append(f"缺少当前已有数据依赖声明：{missing_existing}")
    if unknown:
        problems.append(
            f"未列入白名单的数据依赖名（未知名称）：{unknown}；"
            "不许用含糊文字替代逐字声明"
        )
    if duplicates:
        problems.append(f"data_dependencies 存在重复声明：{duplicates}")
    if problems:
        raise ValueError(
            "data_dependencies 必须逐字且恰好声明 EXISTING_DEPENDENCIES + "
            "EXTERNAL_DEPENDENCIES 共 7 项（无缺失、无多余名称、无重复）："
            + "；".join(problems)
            + f"；应有清单 {list(whitelist)}"
        )


def validate_formula(data: Mapping[str, Any]) -> Formula:
    """校验字典并返回 ``Formula``；任何不合规都必须显式报错、不得静默通过。

    依次执行：映射检查 → 必填检查 → 多余键检查 → 类型检查 → 口径补全与
    ``validate_calibration`` 把关 → ``check_future_function`` →
    ``check_dependencies``，加载即完成未来函数契约与依赖声明校验。
    错误消息一律点名相关字段，便于定位公式
    实例的写法问题。``calibration`` 在构造 frozen ``Formula`` 时即以完整口径
    传入，加载后不再出现空 dict。

    Raises:
        ValueError: 非映射输入、缺必填字段（五字段、``entry_timing`` 或
            ``signal_depends_on_close``）、多余顶层键、字段/元信息类型非法、
            ``entry_timing`` 不在枚举内、``calibration`` 覆盖含未知键或非法取值、
            ``signal_depends_on_close`` 非 bool（``True`` + ``收盘`` 合法）、
            依赖声明不符合 7 项精确白名单
            （缺已有/外部项、未知名称或重复声明）。
    """
    if not isinstance(data, Mapping):
        raise ValueError(
            f"公式必须是 JSON 对象（Mapping），收到 {type(data).__name__}"
        )

    missing = [name for name in _REQUIRED_KEYS if name not in data]
    if missing:
        raise ValueError(f"缺少必填字段：{missing}")

    extra = [key for key in data if key not in _ALLOWED_KEYS]
    if extra:
        raise ValueError(f"多余字段（未知键）：{[repr(key) for key in extra]}")

    for name in FORMULA_FIELDS:
        _check_formula_value(name, data[name])

    entry_timing = _check_entry_timing(data["entry_timing"])
    # 裁定 E：必须显式声明，不做 .get(..., False) 式的静默兜底。
    signal_depends_on_close = _check_signal_flag(data["signal_depends_on_close"])
    # 结构化值深拷贝，避免 Formula 与调用方共享可变容器（含嵌套层）。
    # Task 2：口径覆盖先按已有类型检查，再补全为完整口径；未知键/非法取值
    # 在 resolve_calibration 内即报错，绝不静默调低阈值。
    calibration = resolve_calibration(
        deepcopy(_check_calibration(data.get("calibration", {})))
    )
    dependencies = list(_check_dependencies(data.get("data_dependencies", [])))
    # 末尾再校验一次写入 Formula 的完整口径；Formula 为 frozen，必须在构造时传入。
    validate_calibration(calibration)

    formula = Formula(
        **{name: deepcopy(data[name]) for name in FORMULA_FIELDS},
        entry_timing=entry_timing,
        signal_depends_on_close=signal_depends_on_close,
        calibration=calibration,
        data_dependencies=dependencies,
    )
    # Task 3：加载即把关。裁定 A 用 formula.entry_timing 驱动防未来函数校验，
    # 随后核对外部依赖声明；两函数各自复校口径（裁定 J）。
    check_future_function(formula, formula.entry_timing)
    check_dependencies(formula)
    return formula


def load_formula(path: str | Path) -> Formula:
    """读取 UTF-8（可带 BOM）JSON 公式文件，委托 ``validate_formula`` 校验。

    文件不存在/不可读由 ``OSError`` 原样抛出，不静默回退到默认公式；
    非法 JSON 包成 ``ValueError`` 并附路径与解析错误。
    """
    if not isinstance(path, (str, Path)):
        raise ValueError(f"path 必须是 str 或 Path，收到 {type(path).__name__}")
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"公式文件不是合法 JSON：{path}：{exc}") from exc
    return validate_formula(data)


def to_stage_fields(formula: Formula, *, exit_timing: str = "收盘") -> dict:
    """把 ``Formula`` 搬运成 ``stage.REQUIRED_FIELDS`` 形式的 7 键字典。

    裁定 G：读取 ``Formula.calibration`` 前先 ``validate_calibration`` 复校，
    不递归冻结；事后就地改写的口径会在此被拒。两个 timing 都用既有
    ``_check_entry_timing`` 卡枚举（仅 ``收盘``）、用 ``check_future_function``
    校验声明标志为 bool；``entry_timing`` 取 ``formula.entry_timing``，
    ``exit_timing`` 由调用方用关键字显式给（默认 ``收盘``，即唯一合法值）。
    ``signal_depends_on_close=True`` 与 ``收盘`` 合法，不产生冲突报错。

    只做**字段搬运**：五个中文名经 ``FORMULA_TO_STAGE`` 改名后原样赋给对应
    stage 字段，不生成 ``signal``、不解析规则表达式、不校验/转换条件取值，
    返回值按 ``REQUIRED_FIELDS`` 顺序恰含 7 个键。回测引擎只消费 ``signal``
    列，本字典是配置层规范产物而非可执行信号。

    Raises:
        ValueError: 口径被事后改写、timing 不是 ``收盘``（按裁定 N 点名实际
            字段），或声明标志非 bool。
    """
    validate_calibration(formula.calibration)
    checked_entry = _check_entry_timing(formula.entry_timing)
    checked_exit = _check_entry_timing(exit_timing, "exit_timing")
    # 复用既有契约：直接构造的 Formula 也不能绕过声明标志的 bool 校验。
    # 裁定 N：exit_timing 的检查传 field="exit_timing"，消息点名实际字段。
    check_future_function(formula, checked_entry)
    check_future_function(formula, checked_exit, field="exit_timing")

    fields = {
        "entry_timing": checked_entry,
        "exit_timing": checked_exit,
    }
    for chinese, stage_name in FORMULA_TO_STAGE.items():
        fields[stage_name] = getattr(formula, chinese)
    return {name: fields[name] for name in REQUIRED_FIELDS}
