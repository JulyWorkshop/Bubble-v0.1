"""信号定义与求值：SignalSpec 校验、受限表达式求值与目标持仓状态机（阶段 1 Task 3）。

本模块只做**本地配置解析 + 受限表达式求值 + 状态机**：不抓取数据、不生成交易、
不修改既有引擎/公式层。任何缺失/非法/NaN 都必须 ``ValueError`` 显式报错并点名，
绝不把预热期之后的 NaN 静默当作 False 放过。

SignalSpec（JSON）
------------------
顶层白名单键固定为 ``SIGNAL_SPEC_KEYS``；缺必填键、多余键、类型错均
``ValueError`` 点名。类型检查一律先 ``isinstance``（bool 不当作 int/str）。
``take_profit`` 只允许 ``condition``（必填非空 str）与 ``price``（可选 None/非空
str）。有效止盈挂单价表达式 = 顶层 ``take_profit_price``（非 None 时）否则
``take_profit.price``；两处都给且字符串不同 → ``ValueError`` 点名两键。
``formula`` 非 None 时按 ``PROJECT_ROOT`` 解析相对路径，必须存在且
``load_formula`` 通过，且 ``entry_timing`` 与 ``signal_depends_on_close`` 逐字
一致，否则点名对应字段。

Stage 4 收盘成交迁移（用户 2026-12-21 21:25 决定）：``entry_timing`` 由
``stage.TIMINGS`` 驱动，合法值仅 ``收盘``（旧 timing 一律拒绝）。状态机语义
不变（持仓=1、空仓=0），由 ``engine`` 以当日收盘价成交；``signal_depends_on_close``
仍为必填显式 bool，``True`` + ``收盘`` 合法。

表达式语言（受限）
------------------
允许的 AST 节点：``Expression``、``BinOp(+ - * / & |)``、``UnaryOp(- + not ~)``、
``Compare(> >= < <= == !=)``、``Call(Name)``、``Name``、``Constant(int/float/bool/str)``、
``List``、``Tuple``、``Load``。``Attribute`` / ``Subscript`` / ``Import`` /
``Lambda`` / ``IfExp`` / ``BoolOp(and/or)`` / 推导式等一律拒绝。
说明：brief 的 BinOp 括号只列了 ``+ - * /``，但规范 §10.3 明确逻辑运算符为
``& | ~``，且 Task 4 的尾盘绝技信号 JSON 必须使用 ``&``（如
``count([...]) >= 3`` 与头重脚轻表达式），故白名单同时允许 ``BitAnd`` /
``BitOr``（仍拒绝 ``BoolOp`` 的 ``and`` / ``or``）。
列名仅限 ``ALLOWED_COLUMNS`` 且必须存在于传入 ``columns``；不支持/缺失列 →
``ValueError`` 同时点名表达式与列名。函数白名单固定为 ``ALLOWED_FUNCTIONS``：
``ma, ema, shift, count, abs, min, max, amplitude_target``；``shift`` 的负数
``n`` 被拒绝（防未来函数）；窗口/倍数字面量必须是常量数值。
``evaluate_expression`` 结果必须是 bool dtype 的 ``Series``；数值/其他结果 →
``ValueError`` 点名表达式与实际 dtype。

``amplitude_target(n, mult)``（spec 实现者默认 11）
---------------------------------------------------
窗口固定取当日之前 ``n`` 个交易日（不含当日；不足 ``n`` 日 → NaN）：
``amp = (high - low) / prev_close``（``prev_close`` 缺失/NaN 时用
``close.shift(1)``）；``vol_med = median(volume)``，保留 ``volume <= mult * vol_med``
的日子，``base = median(保留日 amp)``；若窗口内没有保留日（全为放量日）则回退
全部 ``n`` 日 ``amp`` 中位数；输出 ``open * (1 + base)``。中位数按 NaN 跳过
（首行 ``close.shift(1)`` 必为 NaN，若不过滤会使首个有效窗口变 NaN）。
缺 ``volume`` 列 → ``ValueError`` 点名表达式与 ``volume``。

``evaluate_signals``
--------------------
按 ``date`` 升序、重置索引后在新副本上工作，不修改输入 ``df``。``market`` /
``breadth`` 按 ``date`` left merge 到工作帧（只取所需列，不写入输出）。
``prev_close`` 缺失时自动用 ``close.shift(1)``（仅用于求值，不写入输出）。
默认 warmup 由全部表达式 AST 最大回看推断（``ma/ema(x,n)`` → lookback(x)+n，
``shift(x,k)`` → lookback(x)+k，``amplitude_target(n,·)`` → n，其余取子节点最大）。
对每个表达式引用的每一列（含 ``amplitude_target`` 内部使用的 open/high/low/
volume/prev_close），``iloc[effective_warmup:]`` 出现 NaN 即 ``ValueError`` 点名
列名、首个缺失日期与表达式；预热期内 NaN 允许，比较结果按 False 处理（含
``!=``）。价格结果列（``take_profit_price`` / ``stop_loss_price``）在 warmup
之后出现 NaN 同样报错。

状态机：``position=False``，逐行：空仓时 ``entry`` 全部为 True → 持有；持有时
``exit`` / ``stop_loss`` 任一为 True 或 ``take_profit_condition`` 为 True → 空仓；
``signal = 1 if position else 0``（int 列，同日先判入场再判离场；入场触发当日
``signal=1``）。输出为原 ``df`` 列（按 date 升序、重置索引）+ ``signal``；
仅当有效止盈价/止损价表达式存在时追加 ``take_profit_price`` / ``stop_loss_price``
（float）列。

版本记录
--------
- Task 3（2026-12-20）：初版——``SignalSpec`` 白名单/别名/公式一致性校验、
  受限 AST 表达式求值、``amplitude_target`` 挂单价、``evaluate_signals``
  warmup 推断/NaN 校验/market·breadth 合并/目标持仓状态机。
- Stage 4 旧路径迁移（2026-12-21）：timing 合法值随 ``stage.TIMINGS`` 收敛为
  仅 ``收盘``；状态机与表达式/NaN 校验逻辑不变。
"""

from __future__ import annotations

import ast
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .formula import load_formula
from .stage import TIMINGS

__all__ = [
    "ALLOWED_COLUMNS",
    "ALLOWED_FUNCTIONS",
    "PROJECT_ROOT",
    "SIGNAL_SPEC_KEYS",
    "SignalSpec",
    "evaluate_expression",
    "evaluate_signals",
    "load_signal_spec",
    "required_lookback",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent

ALLOWED_COLUMNS: tuple[str, ...] = (
    "open",
    "high",
    "low",
    "close",
    "volume",
    "prev_close",
    "market_close",
    "up_count",
    "limit_down_count",
)

ALLOWED_FUNCTIONS: tuple[str, ...] = (
    "ma",
    "ema",
    "shift",
    "count",
    "abs",
    "min",
    "max",
    "amplitude_target",
)

SIGNAL_SPEC_KEYS: tuple[str, ...] = (
    "name",
    "formula",
    "entry_timing",
    "signal_depends_on_close",
    "entry",
    "exit",
    "stop_loss",
    "take_profit",
    "take_profit_price",
    "stop_loss_price",
    "unevaluated_rules",
    "notes",
)

_REQUIRED_SPEC_KEYS: tuple[str, ...] = (
    "name",
    "entry_timing",
    "signal_depends_on_close",
    "entry",
    "exit",
    "stop_loss",
    "take_profit",
    "unevaluated_rules",
)

_TAKE_PROFIT_KEYS: tuple[str, ...] = ("condition", "price")


# ----------------------------------------------------------- SignalSpec 校验


def _non_empty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"{field} 必须是非空字符串，收到 {value!r}（类型 {type(value).__name__}）"
        )
    return value


def _optional_str(value: Any, field: str) -> str | None:
    if value is None:
        return None
    return _non_empty_str(value, field)


def _str_tuple(value: Any, field: str, *, allow_empty: bool) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(
            f"{field} 类型非法：{type(value).__name__}；应为 list[非空 str]"
        )
    if not allow_empty and len(value) == 0:
        raise ValueError(f"{field} 不能为空列表；至少需要 1 条表达式")
    items: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ValueError(
                f"{field}[{index}] 必须是非空字符串，收到 {item!r}"
                f"（类型 {type(item).__name__}）"
            )
        items.append(item)
    return tuple(items)


def _str_list(value: Any, field: str, *, allow_empty: bool) -> tuple[str, ...]:
    """JSON 列表字段：严格要求 ``list``（JSON 数组），元素为非空 str。"""
    if not isinstance(value, list):
        raise ValueError(
            f"{field} 类型非法：{type(value).__name__}；应为 list[非空 str]"
        )
    return _str_tuple(value, field, allow_empty=allow_empty)


@dataclass(frozen=True)
class SignalSpec:
    """不可变的信号定义（由 ``load_signal_spec`` 从 JSON 构造，也可直接构造）。"""

    name: str
    formula: str | None
    entry_timing: str
    signal_depends_on_close: bool
    entry: tuple[str, ...]
    exit: tuple[str, ...]
    stop_loss: tuple[str, ...]
    take_profit_condition: str
    take_profit_price: str | None
    stop_loss_price: str | None
    unevaluated_rules: tuple[str, ...]
    notes: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _non_empty_str(self.name, "name"))
        object.__setattr__(self, "formula", _optional_str(self.formula, "formula"))
        if not isinstance(self.entry_timing, str) or self.entry_timing not in TIMINGS:
            raise ValueError(
                f"entry_timing 非法值 {self.entry_timing!r}；"
                f"只允许 {' / '.join(TIMINGS)}"
            )
        if not isinstance(self.signal_depends_on_close, bool):
            raise ValueError(
                "signal_depends_on_close 必须是 bool，收到 "
                f"{type(self.signal_depends_on_close).__name__}"
            )
        object.__setattr__(
            self, "entry", _str_tuple(self.entry, "entry", allow_empty=False)
        )
        object.__setattr__(self, "exit", _str_tuple(self.exit, "exit", allow_empty=True))
        object.__setattr__(
            self, "stop_loss", _str_tuple(self.stop_loss, "stop_loss", allow_empty=True)
        )
        object.__setattr__(
            self,
            "take_profit_condition",
            _non_empty_str(self.take_profit_condition, "take_profit.condition"),
        )
        object.__setattr__(
            self,
            "take_profit_price",
            _optional_str(self.take_profit_price, "take_profit_price"),
        )
        object.__setattr__(
            self,
            "stop_loss_price",
            _optional_str(self.stop_loss_price, "stop_loss_price"),
        )
        object.__setattr__(
            self,
            "unevaluated_rules",
            _str_tuple(self.unevaluated_rules, "unevaluated_rules", allow_empty=True),
        )
        if self.notes is None:
            object.__setattr__(self, "notes", "")
        if not isinstance(self.notes, str):
            raise ValueError(
                f"notes 必须是 str 或 None，收到 {type(self.notes).__name__}"
            )


def _validate_signal_spec(data: Any) -> SignalSpec:
    if not isinstance(data, Mapping):
        raise ValueError(
            f"信号定义必须是 JSON 对象（Mapping），收到 {type(data).__name__}"
        )
    missing = [key for key in _REQUIRED_SPEC_KEYS if key not in data]
    if missing:
        raise ValueError(f"信号定义缺少必填字段：{missing}")
    extra = [key for key in data if key not in SIGNAL_SPEC_KEYS]
    if extra:
        raise ValueError(f"信号定义含多余字段（未知键）：{[repr(key) for key in extra]}")

    name = _non_empty_str(data["name"], "name")
    formula = _optional_str(data.get("formula"), "formula")

    entry_timing = data["entry_timing"]
    if not isinstance(entry_timing, str) or entry_timing not in TIMINGS:
        raise ValueError(
            f"entry_timing 非法值 {entry_timing!r}；只允许 {' / '.join(TIMINGS)}"
        )
    flag = data["signal_depends_on_close"]
    if not isinstance(flag, bool):
        raise ValueError(
            "signal_depends_on_close 必须是 bool，收到 "
            f"{type(flag).__name__}（不接受 0/1 或字符串）"
        )

    entry = _str_list(data["entry"], "entry", allow_empty=False)
    exit_rules = _str_list(data["exit"], "exit", allow_empty=True)
    stop_loss = _str_list(data["stop_loss"], "stop_loss", allow_empty=True)
    unevaluated_rules = _str_list(
        data["unevaluated_rules"], "unevaluated_rules", allow_empty=True
    )

    take_profit = data["take_profit"]
    if not isinstance(take_profit, Mapping):
        raise ValueError(
            f"take_profit 类型非法：{type(take_profit).__name__}；应为 dict"
        )
    unknown_tp = [key for key in take_profit if key not in _TAKE_PROFIT_KEYS]
    if unknown_tp:
        raise ValueError(
            f"take_profit 含多余键：{[repr(key) for key in unknown_tp]}；"
            f"只允许 {list(_TAKE_PROFIT_KEYS)}"
        )
    if "condition" not in take_profit:
        raise ValueError("take_profit 缺少必填字段：condition")
    take_profit_condition = _non_empty_str(
        take_profit["condition"], "take_profit.condition"
    )
    tp_inner_price = _optional_str(take_profit.get("price"), "take_profit.price")
    tp_top_price = _optional_str(data.get("take_profit_price"), "take_profit_price")
    if (
        tp_top_price is not None
        and tp_inner_price is not None
        and tp_top_price != tp_inner_price
    ):
        raise ValueError(
            "take_profit_price 与 take_profit.price 不一致（两处都给时必须字符串相同）："
            f"{tp_top_price!r} != {tp_inner_price!r}"
        )
    take_profit_price = tp_top_price if tp_top_price is not None else tp_inner_price
    stop_loss_price = _optional_str(data.get("stop_loss_price"), "stop_loss_price")

    notes_value = data.get("notes", "")
    if notes_value is None:
        notes = ""
    elif isinstance(notes_value, str):
        notes = notes_value
    else:
        raise ValueError(
            f"notes 必须是 str 或 None，收到 {type(notes_value).__name__}"
        )

    spec = SignalSpec(
        name=name,
        formula=formula,
        entry_timing=entry_timing,
        signal_depends_on_close=flag,
        entry=entry,
        exit=exit_rules,
        stop_loss=stop_loss,
        take_profit_condition=take_profit_condition,
        take_profit_price=take_profit_price,
        stop_loss_price=stop_loss_price,
        unevaluated_rules=unevaluated_rules,
        notes=notes,
    )
    if spec.formula is not None:
        _check_formula_reference(spec)
    return spec


def _check_formula_reference(spec: SignalSpec) -> None:
    """校验 spec.formula 指向的公式：存在、load_formula 通过、两项元信息一致。"""
    assert spec.formula is not None
    raw = Path(spec.formula)
    path = raw if raw.is_absolute() else PROJECT_ROOT / raw
    if not path.is_file():
        raise ValueError(
            f"formula 指向的公式文件不存在：{spec.formula!r}（解析路径 {path}）"
        )
    try:
        loaded = load_formula(path)
    except ValueError as exc:
        raise ValueError(
            f"formula 指向的公式文件未通过校验（{spec.formula!r}）：{exc}"
        ) from exc
    except OSError as exc:
        raise ValueError(
            f"formula 指向的公式文件无法读取（{spec.formula!r}）：{exc}"
        ) from exc
    if loaded.entry_timing != spec.entry_timing:
        raise ValueError(
            f"formula.entry_timing（{loaded.entry_timing!r}）与信号定义 "
            f"entry_timing（{spec.entry_timing!r}）不一致；两处必须逐字相同"
        )
    if loaded.signal_depends_on_close != spec.signal_depends_on_close:
        raise ValueError(
            "formula.signal_depends_on_close"
            f"（{loaded.signal_depends_on_close!r}）与信号定义 "
            f"signal_depends_on_close（{spec.signal_depends_on_close!r}）不一致"
        )


def load_signal_spec(path: str | Path) -> SignalSpec:
    """读取 UTF-8（可带 BOM）信号定义 JSON 并校验为 ``SignalSpec``。

    文件不存在/不可读由 ``OSError`` 原样抛出；非法 JSON、非对象、缺/多余键、
    类型错、别名冲突、公式校验失败或元信息不一致均抛 ``ValueError`` 并点名。
    """
    if not isinstance(path, (str, Path)):
        raise ValueError(f"path 必须是 str 或 Path，收到 {type(path).__name__}")
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"信号定义文件不是合法 JSON：{path}：{exc}") from exc
    return _validate_signal_spec(data)


# --------------------------------------------------------------- 表达式解析


class _ExprError(ValueError):
    """受限表达式错误（ValueError 子类；消息一律点名表达式）。"""


_ALLOWED_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.BitAnd, ast.BitOr)
_ALLOWED_UNARYOPS = (ast.USub, ast.UAdd, ast.Not, ast.Invert)
_ALLOWED_CMPOPS = (ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.Eq, ast.NotEq)
_CONSTANT_TYPES = (int, float, bool, str)


@dataclass(frozen=True)
class _ParsedExpression:
    expr: str
    tree: ast.Expression
    columns: tuple[str, ...]
    lookback: int
    uses_amplitude_target: bool


def _parse_expression(expr: Any) -> _ParsedExpression:
    if not isinstance(expr, str) or not expr.strip():
        raise _ExprError(
            f"表达式必须是非空字符串，收到 {expr!r}（类型 {type(expr).__name__}）"
        )
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except (SyntaxError, ValueError) as exc:
        reason = getattr(exc, "msg", None) or str(exc)
        raise _ExprError(f"表达式 {expr!r} 语法错误：{reason}") from exc
    columns: list[str] = []
    state = {"uses_amplitude_target": False}
    lookback = _analyze_node(tree.body, expr, columns, state)
    return _ParsedExpression(
        expr=expr,
        tree=tree,
        columns=tuple(columns),
        lookback=lookback,
        uses_amplitude_target=state["uses_amplitude_target"],
    )


def _const_number(node: ast.AST, expr: str, fname: str) -> int | float:
    value: int | float | None = None
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        value = node.value
    elif (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, (ast.USub, ast.UAdd))
        and isinstance(node.operand, ast.Constant)
        and type(node.operand.value) in (int, float)
    ):
        value = (
            node.operand.value
            if isinstance(node.op, ast.UAdd)
            else -node.operand.value
        )
    if value is None:
        raise _ExprError(
            f"表达式 {expr!r} 的函数 {fname} 的窗口/倍数字面量必须是常量数值，"
            f"收到 {ast.unparse(node)!r}"
        )
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise _ExprError(
            f"表达式 {expr!r} 的函数 {fname} 的数值常量必须是有限数，收到 {value!r}"
        )
    return value


def _const_int(
    node: ast.AST, expr: str, fname: str, *, minimum: int, what: str
) -> int:
    value = _const_number(node, expr, fname)
    if not isinstance(value, int):
        raise _ExprError(
            f"表达式 {expr!r} 的函数 {fname} 的{what}必须是整数常量，收到 {value!r}"
        )
    if value < minimum:
        if fname == "shift":
            raise _ExprError(
                f"表达式 {expr!r} 的函数 shift 的 n 必须为 >= 0 的整数，收到 {value!r}；"
                "负数被拒绝（防未来函数）"
            )
        raise _ExprError(
            f"表达式 {expr!r} 的函数 {fname} 的{what}必须 >= {minimum}，收到 {value!r}"
        )
    return value


def _analyze_node(
    node: ast.AST, expr: str, columns: list[str], state: dict[str, bool]
) -> int:
    """静态校验 AST 并返回回看长度；同时收集引用的列名。"""
    if isinstance(node, ast.Constant):
        if type(node.value) not in _CONSTANT_TYPES:
            raise _ExprError(
                f"表达式 {expr!r} 含不允许的常量 {node.value!r}"
                f"（类型 {type(node.value).__name__}）；只允许 int/float/bool/str"
            )
        return 0
    if isinstance(node, ast.Name):
        name = node.id
        if name not in ALLOWED_COLUMNS:
            raise _ExprError(
                f"表达式 {expr!r} 引用了不支持的列名 {name!r}；"
                f"允许列：{list(ALLOWED_COLUMNS)}"
            )
        if name not in columns:
            columns.append(name)
        return 0
    if isinstance(node, ast.BinOp):
        if not isinstance(node.op, _ALLOWED_BINOPS):
            raise _ExprError(
                f"表达式 {expr!r} 含不允许的运算符 {type(node.op).__name__}；"
                "只允许 + - * / & |"
            )
        return max(
            _analyze_node(node.left, expr, columns, state),
            _analyze_node(node.right, expr, columns, state),
        )
    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _ALLOWED_UNARYOPS):
            raise _ExprError(
                f"表达式 {expr!r} 含不允许的一元运算符 {type(node.op).__name__}"
            )
        return _analyze_node(node.operand, expr, columns, state)
    if isinstance(node, ast.Compare):
        for op in node.ops:
            if not isinstance(op, _ALLOWED_CMPOPS):
                raise _ExprError(
                    f"表达式 {expr!r} 含不允许的比较运算符 {type(op).__name__}；"
                    "只允许 > >= < <= == !="
                )
        lookback = _analyze_node(node.left, expr, columns, state)
        for comparator in node.comparators:
            lookback = max(
                lookback, _analyze_node(comparator, expr, columns, state)
            )
        return lookback
    if isinstance(node, (ast.List, ast.Tuple)):
        lookback = 0
        for elt in node.elts:
            lookback = max(lookback, _analyze_node(elt, expr, columns, state))
        return lookback
    if isinstance(node, ast.Call):
        return _analyze_call(node, expr, columns, state)
    raise _ExprError(
        f"表达式 {expr!r} 含不允许的语法节点 {type(node).__name__}；"
        "禁止属性访问/下标/导入/lambda/条件表达式/and·or/推导式等"
    )


def _analyze_call(
    node: ast.Call, expr: str, columns: list[str], state: dict[str, bool]
) -> int:
    if not isinstance(node.func, ast.Name):
        raise _ExprError(
            f"表达式 {expr!r} 只允许调用白名单函数 {list(ALLOWED_FUNCTIONS)}，"
            f"不允许对 {type(node.func).__name__} 调用"
        )
    fname = node.func.id
    if fname not in ALLOWED_FUNCTIONS:
        raise _ExprError(
            f"表达式 {expr!r} 调用了不允许的函数 {fname!r}；"
            f"允许函数：{list(ALLOWED_FUNCTIONS)}"
        )
    if node.keywords:
        raise _ExprError(f"表达式 {expr!r} 的函数 {fname} 不允许关键字参数")
    args = node.args
    if any(isinstance(arg, ast.Starred) for arg in args):
        raise _ExprError(f"表达式 {expr!r} 的函数 {fname} 不允许 *args 展开")

    if fname in ("ma", "ema"):
        if len(args) != 2:
            raise _ExprError(
                f"表达式 {expr!r} 的函数 {fname} 需要恰好 2 个参数 (x, n)"
            )
        base = _analyze_node(args[0], expr, columns, state)
        n = _const_int(args[1], expr, fname, minimum=1, what="窗口 n")
        return base + n
    if fname == "shift":
        if len(args) != 2:
            raise _ExprError(f"表达式 {expr!r} 的函数 shift 需要恰好 2 个参数 (x, n)")
        base = _analyze_node(args[0], expr, columns, state)
        n = _const_int(args[1], expr, fname, minimum=0, what="n")
        return base + n
    if fname == "count":
        if len(args) != 1:
            raise _ExprError(
                f"表达式 {expr!r} 的函数 count 需要恰好 1 个参数（条件列表/元组）"
            )
        arg = args[0]
        if not isinstance(arg, (ast.List, ast.Tuple)):
            raise _ExprError(
                f"表达式 {expr!r} 的函数 count 只接受列表或元组参数，"
                f"收到 {type(arg).__name__}"
            )
        if len(arg.elts) == 0:
            raise _ExprError(f"表达式 {expr!r} 的函数 count 参数不能为空列表")
        lookback = 0
        for elt in arg.elts:
            lookback = max(lookback, _analyze_node(elt, expr, columns, state))
        return lookback
    if fname == "abs":
        if len(args) != 1:
            raise _ExprError(f"表达式 {expr!r} 的函数 abs 需要恰好 1 个参数")
        return _analyze_node(args[0], expr, columns, state)
    if fname in ("min", "max"):
        if len(args) < 2:
            raise _ExprError(
                f"表达式 {expr!r} 的函数 {fname} 需要至少 2 个参数"
            )
        lookback = 0
        for arg in args:
            lookback = max(lookback, _analyze_node(arg, expr, columns, state))
        return lookback
    # amplitude_target
    if len(args) != 2:
        raise _ExprError(
            f"表达式 {expr!r} 的函数 amplitude_target 需要恰好 2 个参数 (n, mult)"
        )
    n = _const_int(args[0], expr, "amplitude_target", minimum=1, what="窗口 n")
    mult = _const_number(args[1], expr, "amplitude_target")
    try:
        mult_ok = math.isfinite(mult) and mult > 0
    except (OverflowError, TypeError):
        mult_ok = False
    if not mult_ok:
        raise _ExprError(
            f"表达式 {expr!r} 的函数 amplitude_target 的倍数 mult 必须是有限正数，"
            f"收到 {mult!r}"
        )
    state["uses_amplitude_target"] = True
    return n


# --------------------------------------------------------------- 表达式求值


def _is_nan_scalar(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, (float, np.floating)):
        return bool(np.isnan(value))
    return False


def _apply_compare(op: ast.cmpop, left: Any, right: Any, expr: str) -> Any:
    try:
        if isinstance(op, ast.Gt):
            res = left > right
        elif isinstance(op, ast.GtE):
            res = left >= right
        elif isinstance(op, ast.Lt):
            res = left < right
        elif isinstance(op, ast.LtE):
            res = left <= right
        elif isinstance(op, ast.Eq):
            res = left == right
        elif isinstance(op, ast.NotEq):
            res = left != right
        else:
            raise _ExprError(
                f"表达式 {expr!r} 含不允许的比较运算符 {type(op).__name__}"
            )
    except _ExprError:
        raise
    except Exception as exc:
        raise _ExprError(
            f"表达式 {expr!r} 比较运算失败：{type(exc).__name__}: {exc}"
        ) from exc
    if isinstance(res, pd.Series):
        if res.isna().any():
            res = res.fillna(False)
        if res.dtype != bool:
            res = res.astype(bool)
        # 预热期 NaN 的比较一律按 False 处理（含 != 在 pandas 中对 NaN 返回 True）。
        for side in (left, right):
            if isinstance(side, pd.Series):
                res = res & side.notna()
            elif _is_nan_scalar(side):
                res = res & False
        return res.astype(bool)
    if _is_nan_scalar(left) or _is_nan_scalar(right):
        return False
    return bool(res)


def _series_to_float(series: Any, name: str, expr: str) -> np.ndarray:
    if not isinstance(series, pd.Series):
        raise _ExprError(
            f"表达式 {expr!r} 的 amplitude_target 需要列 {name!r} 为 pandas Series，"
            f"收到 {type(series).__name__}"
        )
    try:
        numeric = pd.to_numeric(series, errors="raise")
        return numeric.to_numpy(dtype=float)
    except _ExprError:
        raise
    except Exception as exc:
        raise _ExprError(
            f"表达式 {expr!r} 的 amplitude_target 列 {name!r} 不是数值列：{exc}"
        ) from exc


def _amplitude_target(
    columns: Mapping[str, Any], n: int, mult: float, expr: str
) -> pd.Series:
    required = ("open", "high", "low", "volume")
    missing = [col for col in required if col not in columns]
    if missing:
        raise _ExprError(
            f"表达式 {expr!r} 的 amplitude_target 缺少列 {missing}；"
            "需要 open/high/low/volume 与 prev_close（缺失时用 close.shift(1)）"
        )
    open_arr = _series_to_float(columns["open"], "open", expr)
    high_arr = _series_to_float(columns["high"], "high", expr)
    low_arr = _series_to_float(columns["low"], "low", expr)
    volume_arr = _series_to_float(columns["volume"], "volume", expr)
    index = columns["open"].index
    n_rows = len(open_arr)

    close_series = columns.get("close")
    prev_series = columns.get("prev_close")
    if prev_series is not None:
        prev_arr = _series_to_float(prev_series, "prev_close", expr)
        if np.isnan(prev_arr).any():
            if close_series is None:
                raise _ExprError(
                    f"表达式 {expr!r} 的 amplitude_target 缺少列 'close'："
                    "prev_close 含 NaN 时需要用 close.shift(1) 回退"
                )
            close_arr = _series_to_float(close_series, "close", expr)
            fallback = pd.Series(close_arr, index=index).shift(1).to_numpy(dtype=float)
            prev_arr = np.where(np.isnan(prev_arr), fallback, prev_arr)
    else:
        if close_series is None:
            raise _ExprError(
                f"表达式 {expr!r} 的 amplitude_target 缺少列 'close'："
                "prev_close 缺失时需要用 close.shift(1)"
            )
        close_arr = _series_to_float(close_series, "close", expr)
        prev_arr = pd.Series(close_arr, index=index).shift(1).to_numpy(dtype=float)

    for arr, name in (
        (high_arr, "high"),
        (low_arr, "low"),
        (volume_arr, "volume"),
        (prev_arr, "prev_close"),
    ):
        if len(arr) != n_rows:
            raise _ExprError(
                f"表达式 {expr!r} 的 amplitude_target 各列长度不一致："
                f"open={n_rows}，{name}={len(arr)}"
            )

    amp = (high_arr - low_arr) / prev_arr
    out = np.full(n_rows, np.nan, dtype=float)
    for t in range(n, n_rows):
        window_amp = amp[t - n : t]
        window_vol = volume_arr[t - n : t]
        if np.all(np.isnan(window_vol)):
            vol_med = np.nan
        else:
            vol_med = float(np.nanmedian(window_vol))
        if math.isfinite(vol_med):
            kept_mask = window_vol <= mult * vol_med
        else:
            kept_mask = np.zeros(n, dtype=bool)
        kept_amp = window_amp[kept_mask]
        kept_amp = kept_amp[~np.isnan(kept_amp)]
        if kept_amp.size > 0:
            base = float(np.median(kept_amp))
        else:
            all_amp = window_amp[~np.isnan(window_amp)]
            if all_amp.size == 0:
                continue
            base = float(np.median(all_amp))
        out[t] = open_arr[t] * (1.0 + base)
    return pd.Series(out, index=index, dtype=float)


def _call_function(
    fname: str,
    args: list[Any],
    columns: Mapping[str, Any],
    expr: str,
) -> Any:
    if fname in ("ma", "ema"):
        x, n = args
        if not isinstance(x, pd.Series):
            raise _ExprError(
                f"表达式 {expr!r} 的函数 {fname} 的第一个参数必须是 Series/列，"
                f"收到 {type(x).__name__}"
            )
        if not (
            pd.api.types.is_numeric_dtype(x.dtype)
            or pd.api.types.is_bool_dtype(x.dtype)
        ):
            raise _ExprError(
                f"表达式 {expr!r} 的函数 {fname} 只接受数值列，实际 dtype={x.dtype}"
            )
        if fname == "ma":
            return x.rolling(window=n, min_periods=n).mean()
        return x.ewm(span=n, adjust=False).mean()
    if fname == "shift":
        x, n = args
        if not isinstance(x, pd.Series):
            raise _ExprError(
                f"表达式 {expr!r} 的函数 shift 的第一个参数必须是 Series/列，"
                f"收到 {type(x).__name__}"
            )
        return x.shift(n)
    if fname == "count":
        items = args[0]
        if not isinstance(items, (list, tuple)) or len(items) == 0:
            raise _ExprError(f"表达式 {expr!r} 的函数 count 需要非空列表/元组")
        total: pd.Series | None = None
        for index, item in enumerate(items):
            if not isinstance(item, pd.Series) or not pd.api.types.is_bool_dtype(
                item.dtype
            ):
                raise _ExprError(
                    f"表达式 {expr!r} 的函数 count 第 {index} 个元素必须是布尔 Series，"
                    f"收到 {type(item).__name__}（dtype={getattr(item, 'dtype', None)}）"
                )
            counts = item.astype("int64")
            total = counts if total is None else total + counts
        assert total is not None
        return total
    if fname == "abs":
        x = args[0]
        if isinstance(x, pd.Series):
            return x.abs()
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            return abs(x)
        raise _ExprError(
            f"表达式 {expr!r} 的函数 abs 只接受数值 Series 或数值常量，"
            f"收到 {type(x).__name__}"
        )
    if fname in ("min", "max"):
        func = np.minimum if fname == "min" else np.maximum
        for index, item in enumerate(args):
            if isinstance(item, pd.Series):
                if not (
                    pd.api.types.is_numeric_dtype(item.dtype)
                    or pd.api.types.is_bool_dtype(item.dtype)
                ):
                    raise _ExprError(
                        f"表达式 {expr!r} 的函数 {fname} 第 {index} 个参数不是数值 "
                        f"Series：dtype={item.dtype}"
                    )
            elif isinstance(item, bool) or not isinstance(
                item, (int, float, np.integer, np.floating)
            ):
                raise _ExprError(
                    f"表达式 {expr!r} 的函数 {fname} 第 {index} 个参数必须是 Series "
                    f"或数值常量，收到 {type(item).__name__}"
                )
        result = args[0]
        for other in args[1:]:
            result = func(result, other)
        return result
    if fname == "amplitude_target":
        n, mult = args
        return _amplitude_target(columns, n, mult, expr)
    raise _ExprError(f"表达式 {expr!r} 调用了不允许的函数 {fname!r}")


def _eval_node(node: ast.AST, columns: Mapping[str, Any], expr: str) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return columns[node.id]
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, columns, expr)
        right = _eval_node(node.right, columns, expr)
        op = node.op
        if isinstance(op, ast.Add):
            return left + right
        if isinstance(op, ast.Sub):
            return left - right
        if isinstance(op, ast.Mult):
            return left * right
        if isinstance(op, ast.Div):
            return left / right
        if isinstance(op, ast.BitAnd):
            return left & right
        if isinstance(op, ast.BitOr):
            return left | right
        raise _ExprError(f"表达式 {expr!r} 含不允许的运算符 {type(op).__name__}")
    if isinstance(node, ast.UnaryOp):
        operand = _eval_node(node.operand, columns, expr)
        op = node.op
        if isinstance(op, ast.USub):
            return -operand
        if isinstance(op, ast.UAdd):
            return +operand
        if isinstance(op, ast.Invert):
            return ~operand
        if isinstance(op, ast.Not):
            if isinstance(operand, pd.Series):
                if not pd.api.types.is_bool_dtype(operand.dtype):
                    raise _ExprError(
                        f"表达式 {expr!r} 的 not 只适用于布尔 Series，"
                        f"实际 dtype={operand.dtype}"
                    )
                return ~operand
            return not operand
        raise _ExprError(
            f"表达式 {expr!r} 含不允许的一元运算符 {type(op).__name__}"
        )
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, columns, expr)
        result: Any = None
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval_node(comparator, columns, expr)
            piece = _apply_compare(op, left, right, expr)
            result = piece if result is None else (result & piece)
            left = right
        return result
    if isinstance(node, (ast.List, ast.Tuple)):
        values = [_eval_node(elt, columns, expr) for elt in node.elts]
        return values if isinstance(node, ast.List) else tuple(values)
    if isinstance(node, ast.Call):
        assert isinstance(node.func, ast.Name)
        fname = node.func.id
        arg_values = [_eval_node(arg, columns, expr) for arg in node.args]
        return _call_function(fname, arg_values, columns, expr)
    raise _ExprError(
        f"表达式 {expr!r} 含不允许的语法节点 {type(node).__name__}"
    )


def _required_columns(
    parsed: _ParsedExpression, columns: Mapping[str, Any]
) -> list[str]:
    """表达式需要的列：显式引用的列 + amplitude_target 内部使用的列。"""
    required = list(parsed.columns)
    if parsed.uses_amplitude_target:
        for col in ("open", "high", "low", "volume"):
            if col not in required:
                required.append(col)
        prev = columns.get("prev_close")
        if prev is None:
            if "close" not in required:
                required.append("close")
        elif isinstance(prev, pd.Series) and bool(prev.isna().any()):
            if "close" not in required:
                required.append("close")
    return required


def _check_columns(parsed: _ParsedExpression, columns: Mapping[str, Any]) -> None:
    expr = parsed.expr
    required = _required_columns(parsed, columns)
    missing = [col for col in required if col not in columns]
    if missing:
        raise _ExprError(
            f"表达式 {expr!r} 缺少列 {missing}；传入数据不含该列"
            f"（允许列：{list(ALLOWED_COLUMNS)}）"
        )
    for col in required:
        if not isinstance(columns[col], pd.Series):
            raise _ExprError(
                f"表达式 {expr!r} 引用的列 {col!r} 必须是 pandas Series，"
                f"收到 {type(columns[col]).__name__}"
            )


def _evaluate_raw(
    parsed: _ParsedExpression, columns: Mapping[str, Any]
) -> Any:
    try:
        return _eval_node(parsed.tree.body, columns, parsed.expr)
    except _ExprError:
        raise
    except Exception as exc:
        raise _ExprError(
            f"表达式 {parsed.expr!r} 求值失败：{type(exc).__name__}: {exc}"
        ) from exc


def _evaluate_bool(
    parsed: _ParsedExpression, columns: Mapping[str, Any]
) -> pd.Series:
    expr = parsed.expr
    result = _evaluate_raw(parsed, columns)
    if not isinstance(result, pd.Series):
        raise _ExprError(
            f"表达式 {expr!r} 结果必须是布尔 Series，实际为 {type(result).__name__}"
            f"（dtype={getattr(result, 'dtype', None)}）"
        )
    if not pd.api.types.is_bool_dtype(result.dtype):
        raise _ExprError(
            f"表达式 {expr!r} 结果必须是 bool dtype 的 Series，实际 dtype={result.dtype}"
        )
    if result.dtype != bool:
        result = result.fillna(False).astype(bool)
    return result


def _evaluate_numeric(
    parsed: _ParsedExpression,
    columns: Mapping[str, Any],
    warmup: int,
    dates: pd.Series,
) -> pd.Series:
    expr = parsed.expr
    result = _evaluate_raw(parsed, columns)
    if not isinstance(result, pd.Series):
        raise _ExprError(
            f"表达式 {expr!r} 作为价格表达式必须返回数值 Series，"
            f"实际为 {type(result).__name__}（dtype={getattr(result, 'dtype', None)}）"
        )
    if pd.api.types.is_bool_dtype(result.dtype) or not (
        pd.api.types.is_integer_dtype(result.dtype)
        or pd.api.types.is_float_dtype(result.dtype)
    ):
        raise _ExprError(
            f"表达式 {expr!r} 作为价格表达式必须是数值 dtype 的 Series，"
            f"实际 dtype={result.dtype}"
        )
    tail = result.iloc[warmup:]
    if len(tail) > 0:
        na_mask = tail.isna().to_numpy()
        if na_mask.any():
            pos = warmup + int(np.flatnonzero(na_mask)[0])
            raise _ExprError(
                f"表达式 {expr!r} 的价格结果在预热期（{warmup} 行）之后出现 NaN："
                f"首个日期 {dates.iloc[pos]}"
            )
    try:
        return result.astype(float)
    except Exception as exc:
        raise _ExprError(
            f"表达式 {expr!r} 的价格结果无法转换为 float：{exc}"
        ) from exc


def evaluate_expression(expr: str, columns: Mapping[str, pd.Series]) -> pd.Series:
    """在受限表达式语言下求值，结果必须是 bool dtype 的 ``Series``。

    Raises:
        ValueError: 表达式非字符串/语法错误/含不允许的 AST 节点或运算符/
            未知函数/非法常量参数/引用了不支持或缺失的列/求值异常/
            结果不是 bool dtype 的 Series。消息一律点名表达式（缺列同时点名列名）。
    """
    if not isinstance(columns, Mapping):
        raise _ExprError(
            f"columns 必须是 Mapping[str, pd.Series]，收到 {type(columns).__name__}"
        )
    parsed = _parse_expression(expr)
    _check_columns(parsed, columns)
    return _evaluate_bool(parsed, columns)


# ------------------------------------------------------------ evaluate_signals


def _merge_aux(
    work: pd.DataFrame,
    aux: Any,
    label: str,
    required: tuple[str, ...],
    value_columns: tuple[str, ...],
) -> pd.DataFrame:
    if not isinstance(aux, pd.DataFrame):
        raise ValueError(
            f"{label} 必须是 pandas DataFrame，收到 {type(aux).__name__}"
        )
    missing = [col for col in required if col not in aux.columns]
    if missing:
        raise ValueError(f"{label} 缺少必需列：{missing}；需要 {list(required)}")
    duplicated = aux["date"].duplicated()
    if bool(duplicated.any()):
        dup_dates = aux.loc[duplicated, "date"].tolist()
        raise ValueError(f"{label} 的 date 存在重复日期：{dup_dates[:5]}")
    part = aux[list(required)].copy()
    drop_cols = [col for col in value_columns if col in work.columns]
    if drop_cols:
        work = work.drop(columns=drop_cols)
    try:
        merged = work.merge(part, on="date", how="left", sort=False)
    except Exception as exc:
        raise ValueError(
            f"{label} 与 df 按 date 合并失败：{type(exc).__name__}: {exc}"
        ) from exc
    return merged.reset_index(drop=True)


def evaluate_signals(
    df: pd.DataFrame,
    spec: SignalSpec,
    *,
    market: pd.DataFrame | None = None,
    breadth: pd.DataFrame | None = None,
    warmup: int | None = None,
) -> pd.DataFrame:
    """按 ``spec`` 求值条件并运行目标持仓状态机，返回追加 ``signal`` 的新帧。

    输入 ``df`` 不被修改；输出按 ``date`` 升序、重置索引，列为原 ``df`` 列 +
    ``signal``（int 0/1），仅当对应表达式存在时追加 ``take_profit_price`` /
    ``stop_loss_price``（float）。``market`` / ``breadth`` 按 ``date`` left merge
    到内部工作帧（只取所需列，不写入输出）；``prev_close`` 缺失时内部自动用
    ``close.shift(1)``。

    Raises:
        ValueError: 参数类型错、``df`` 缺基础列、``warmup`` 非 >=0 int、
            ``market`` / ``breadth`` 缺列或 date 重复、表达式非法/缺列、
            表达式引用的列在 warmup 之后存在 NaN、价格结果在 warmup 之后
            出现 NaN 或不是数值、状态机输入异常。消息点名列/日期/表达式。
    """
    if not isinstance(df, pd.DataFrame):
        raise ValueError(f"df 必须是 pandas DataFrame，收到 {type(df).__name__}")
    if not isinstance(spec, SignalSpec):
        raise ValueError(f"spec 必须是 SignalSpec，收到 {type(spec).__name__}")
    base_columns = ("date", "open", "high", "low", "close")
    missing_base = [col for col in base_columns if col not in df.columns]
    if missing_base:
        raise ValueError(f"df 缺少必需列：{missing_base}；需要 {list(base_columns)}")
    if warmup is not None:
        if isinstance(warmup, bool) or not isinstance(warmup, int) or warmup < 0:
            raise ValueError(
                f"warmup 必须是 >= 0 的 int（不接受 bool/负数/非整数），收到 {warmup!r}"
            )
    if not spec.entry:
        raise ValueError("spec.entry 不能为空；至少需要 1 条入场表达式")

    original_columns = list(df.columns)
    work = df.copy()
    work = work.sort_values("date", kind="mergesort").reset_index(drop=True)
    if market is not None:
        work = _merge_aux(
            work, market, "market", ("date", "market_close"), ("market_close",)
        )
    if breadth is not None:
        work = _merge_aux(
            work,
            breadth,
            "breadth",
            ("date", "up_count", "limit_down_count"),
            ("up_count", "limit_down_count"),
        )

    columns: dict[str, Any] = {col: work[col] for col in work.columns}
    if "prev_close" not in columns:
        columns["prev_close"] = work["close"].shift(1)

    ordered_exprs: list[str] = []
    parsed_by_expr: dict[str, _ParsedExpression] = {}

    def register(expr: str) -> None:
        if expr not in parsed_by_expr:
            parsed_by_expr[expr] = _parse_expression(expr)
            ordered_exprs.append(expr)

    for expr in spec.entry:
        register(expr)
    for expr in spec.exit:
        register(expr)
    for expr in spec.stop_loss:
        register(expr)
    register(spec.take_profit_condition)
    if spec.take_profit_price is not None:
        register(spec.take_profit_price)
    if spec.stop_loss_price is not None:
        register(spec.stop_loss_price)

    for expr in ordered_exprs:
        _check_columns(parsed_by_expr[expr], columns)

    if warmup is None:
        effective_warmup = max(
            parsed_by_expr[expr].lookback for expr in ordered_exprs
        )
    else:
        effective_warmup = warmup

    dates = work["date"]
    for expr in ordered_exprs:
        parsed = parsed_by_expr[expr]
        for col in _required_columns(parsed, columns):
            series = columns[col]
            tail = series.iloc[effective_warmup:]
            if len(tail) == 0:
                continue
            na_mask = tail.isna().to_numpy()
            if na_mask.any():
                pos = effective_warmup + int(np.flatnonzero(na_mask)[0])
                raise ValueError(
                    f"表达式 {expr!r} 引用的列 {col!r} 在预热期"
                    f"（{effective_warmup} 行）之后存在缺失值："
                    f"首个缺失日期 {dates.iloc[pos]}"
                )

    entry_arrays = [
        _evaluate_bool(parsed_by_expr[expr], columns).to_numpy(dtype=bool)
        for expr in spec.entry
    ]
    exit_arrays = [
        _evaluate_bool(parsed_by_expr[expr], columns).to_numpy(dtype=bool)
        for expr in spec.exit
    ]
    stop_arrays = [
        _evaluate_bool(parsed_by_expr[expr], columns).to_numpy(dtype=bool)
        for expr in spec.stop_loss
    ]
    tp_cond_array = _evaluate_bool(
        parsed_by_expr[spec.take_profit_condition], columns
    ).to_numpy(dtype=bool)

    tp_price_series: pd.Series | None = None
    if spec.take_profit_price is not None:
        tp_price_series = _evaluate_numeric(
            parsed_by_expr[spec.take_profit_price],
            columns,
            effective_warmup,
            dates,
        )
    sl_price_series: pd.Series | None = None
    if spec.stop_loss_price is not None:
        sl_price_series = _evaluate_numeric(
            parsed_by_expr[spec.stop_loss_price],
            columns,
            effective_warmup,
            dates,
        )

    n_rows = len(work)
    signals = np.zeros(n_rows, dtype=np.int64)
    position = False
    for i in range(n_rows):
        if not position:
            if all(bool(arr[i]) for arr in entry_arrays):
                position = True
        else:
            if (
                any(bool(arr[i]) for arr in exit_arrays)
                or any(bool(arr[i]) for arr in stop_arrays)
                or bool(tp_cond_array[i])
            ):
                position = False
        signals[i] = 1 if position else 0

    out = work[original_columns].copy()
    out["signal"] = signals
    if tp_price_series is not None:
        out["take_profit_price"] = tp_price_series.to_numpy(dtype=float)
    if sl_price_series is not None:
        out["stop_loss_price"] = sl_price_series.to_numpy(dtype=float)
    return out


def required_lookback(spec: SignalSpec) -> int:
    """返回 ``spec`` 全部表达式经 AST 推断所需的预热行数（最大 lookback）。

    与 ``evaluate_signals`` 未显式传 ``warmup`` 时的推断口径一致：覆盖
    ``entry`` / ``exit`` / ``stop_loss`` / ``take_profit_condition``，以及存在
    时的 ``take_profit_price`` / ``stop_loss_price`` 表达式；取各表达式
    ``_parse_expression(...).lookback`` 的最大值。调用方（pipeline）据此决定
    扩展取数长度与预热说明，避免把需要更长回看的策略误判为预热充足。

    Raises:
        ValueError: ``spec`` 不是 ``SignalSpec``、``entry`` 为空，或任一表达式
            非法（消息由表达式解析给出并点名表达式）。
    """
    if not isinstance(spec, SignalSpec):
        raise ValueError(f"spec 必须是 SignalSpec，收到 {type(spec).__name__}")
    if not spec.entry:
        raise ValueError("spec.entry 不能为空；至少需要 1 条入场表达式")
    expressions: list[str] = []
    seen: set[str] = set()
    for expr in (
        *spec.entry,
        *spec.exit,
        *spec.stop_loss,
        spec.take_profit_condition,
    ):
        if expr not in seen:
            seen.add(expr)
            expressions.append(expr)
    for optional in (spec.take_profit_price, spec.stop_loss_price):
        if optional is not None and optional not in seen:
            seen.add(optional)
            expressions.append(optional)
    return max(_parse_expression(expr).lookback for expr in expressions)
