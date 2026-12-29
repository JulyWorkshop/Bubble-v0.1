"""Stage 4 安全表达式/指标引擎（设计 §7；Task 1）。

本模块是**全新、隔离**的表达式层，不修改也不复用旧 ``bubble.signal`` 的全局状态。
它只做三件事：AST 白名单解析与静态类型/权限校验、列/指标向量化求值、
把原始数据缺失与有效算术非有限分开处理。求值过程不调用 ``eval``/``exec``，
只处理白名单 AST 节点、数值数组与布尔数组。

公共接口
--------
``parse_entry_condition(expr, *, path="expression")``
    entry / buy 条件；顶层必须是布尔表达式。允许列见 ``_ENTRY_COLUMNS``。
``parse_stop_loss(expr, *, path="expression")``
    stop_loss 条件；在 entry 列基础上额外允许 ``entry_price``、``holding_days``。
``parse_price(expr, *, path="expression")``
    close_condition / take_profit 的目标价；只允许 ``entry_price``、``open``、
    ``prev_close``、有限数字常量、``+ - * /``、一元 ``+ -`` 与括号；无函数、
    无比较/布尔运算、无其它列（§7.4 防未来）。
返回的 ``ParsedExpression`` 提供 ``evaluate(columns, *, length=None) -> Evaluation``。

关键口径（与设计 §7 / builder-check 裁定一致）
------------------------------------------------
- **lookback 是首个 ready 的 0 基行索引**：``ready = (row_index >= lookback)``。
  窗口函数需要 k 根有效 bar 时贡献 ``k-1``（``ma(x,n)`` 为 ``n-1``，
  ``rsi(x,n)`` / ``atr(n)`` 为 ``n``，``std(x,n)`` 为 ``n-1``，``shift(x,n)`` 为 ``n``），
  并叠加输入表达式的 lookback；``prev_close`` 列首行为 NaN，故引用它至少贡献 1。
  同一表达式有多个子表达式时取最大值。
- **常量/非数组求值**：若引用列中存在数组，行数从第一个数组推断；若均为标量
  （或表达式是常量），用关键字参数 ``length``；映射里带有未引用数组时，也可
  从其推断（便于下游把整帧列传给常量条件）。显式 ``length`` 必须与非标量引用列
  长度一致；所有非标量引用列必须等长（按位置对齐，不做 pandas 索引重排）。
- **原始缺失 = 硬失败**：在 ``ready`` 行上，任一被引用原始列为 NaN/±Inf 即
  ``ValueError``（点名 path、表达式、列、首个行索引）。``prev_close`` 第 0 行
  因 lookback≥1 属于预热行，合法 NaN 被允许。预热行（``ready=False``）不检查
  原始 NaN：它们随 ``shift`` 进入 ready 行后按算术/传播非有限计，而非原始硬失败。
- **算术非有限 = 中性值 + nonfinite**：任何数值子表达式出现 NaN/±Inf（除零、
  0/0、溢出等）会在同一行“粘性”传播到最终结果：条件值强制 ``False``，
  价格值强制中性 ``0.0``；对应 ``ready`` 行 ``nonfinite=True``。布尔组合中
  即使另一支为真，该行整条规则也不触发（设计：“该行该规则视为不触发”）。
  预热行的 nonfinite 始终为 False，且不抛错。
- **价格结果**：仅当 ``ready`` 且有限、且 ``> 0`` 时保留数值；``<=0`` / NaN / Inf
  一律 ``nonfinite=True``、``values=0.0``。因此 ``Evaluation.values`` 对价格
  永远是有限 float64（无 NaN）：合法值为正价格，非法/未就绪为中性 0。
  ``entry_price`` / ``holding_days`` 作为原始列在 ready 行必须有限，否则
  ``ValueError``（退出用持仓状态列不走 nonfinite 宽限）。
- **布尔规则**：只允许数值比较（``< <= > >= == !=``，禁止链式比较）产生布尔；
  ``& | ~`` 只接受布尔操作数；比较式参与 ``& | ~`` 时必须显式加括号，否则
  Python 优先级会误解析，静态类型/链式检查会以“请加括号”报错。Python 的
  ``and/or/not``、条件表达式、属性、下标、lambda、容器、f-string、``** % //``
  等一律拒绝。布尔字面量 ``True/False`` 只可用于条件表达式的布尔位置
  （不能当数字），并支持常量布尔表达式（如 ``1 == 1``）。
- **指标定义**（均基于传入的该股票有效交易日序列；逐行因果、无未来）：
  ``ma`` n 日简单均值；``ema`` ``adjust=False, min_periods=n``（首值即种子）；
  ``std`` n 日样本标准差（ddof=1，n≥2）；``highest/lowest`` 含当日 n 日极值；
  ``shift(x,n)`` 向后移 n 行（n≥0）；``rsi(x,n)`` 经典 Wilder：前 n 个涨跌幅的
  简单均值作种子，之后 ``avg=(avg*(n-1)+cur)/n``；平均亏损=0 且平均上涨>0 →100，
  两者皆 0 →50，上涨=0 且亏损>0 →0；``atr(n)`` 用 ``high/low/prev_close``：
  ``TR_1..TR_n`` 简单均值作种子（TR 自 index 1 起，TR_0 不存在），之后 Wilder
  平滑；``count(cond,...)`` 逐行真值个数；``abs/min/max`` 逐元素运算。
  窗口/位移 n 必须是正整数常量（``shift`` 允许 0；``std`` ≥2），且 ≤1000。
- **权限**：entry/buy 不含 ``entry_price``/``holding_days``；stop_loss 额外允许
  两者；price 仅 ``entry_price/open/prev_close`` + 常量 + 四则/一元正负，
  无任何函数（含 abs/ma 等）、无比较/布尔/其它列。
- **纯函数**：不修改入参（数组/Series 均复制进内部环境）、无缓存状态；
  每次求值返回新的 ndarray。错误一律 ``ValueError``，消息包含 ``path``、
  规范化后的表达式与出错位置/字段/列/函数名及允许集合。

版本：Task 1（2026-12-21）初版。
"""

from __future__ import annotations

import ast
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, NoReturn

import numpy as np
import pandas as pd

__all__ = [
    "Evaluation",
    "ParsedExpression",
    "parse_entry_condition",
    "parse_price",
    "parse_stop_loss",
]


# --------------------------------------------------------------------------- 模式/白名单常量

_ENTRY_COLUMNS: tuple[str, ...] = (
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
)
_STOP_LOSS_COLUMNS: tuple[str, ...] = _ENTRY_COLUMNS + ("entry_price", "holding_days")
_PRICE_COLUMNS: tuple[str, ...] = ("entry_price", "open", "prev_close")
_ALL_COLUMNS: frozenset[str] = frozenset(_STOP_LOSS_COLUMNS)

_FUNCTION_NAMES: tuple[str, ...] = (
    "ma",
    "ema",
    "rsi",
    "atr",
    "std",
    "highest",
    "lowest",
    "shift",
    "count",
    "abs",
    "min",
    "max",
)
_FUNCTION_SET: frozenset[str] = frozenset(_FUNCTION_NAMES)

# 浮点窗口/位移常量允许范围（含端点）。
_WINDOW_LIMITS: dict[str, tuple[int, int]] = {
    "ma": (1, 1000),
    "ema": (1, 1000),
    "rsi": (1, 1000),
    "highest": (1, 1000),
    "lowest": (1, 1000),
}

_MODE_COLUMNS: dict[str, frozenset[str]] = {
    "entry": frozenset(_ENTRY_COLUMNS),
    "stop_loss": frozenset(_STOP_LOSS_COLUMNS),
    "price": frozenset(_PRICE_COLUMNS),
}
_MODE_LABEL: dict[str, str] = {
    "entry": "条件表达式",
    "stop_loss": "条件表达式",
    "price": "price 表达式",
}

_BINOP_SYMBOLS: dict[type[ast.operator], str] = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.BitAnd: "&",
    ast.BitOr: "|",
    ast.Pow: "**",
    ast.Mod: "%",
    ast.FloorDiv: "//",
    ast.BitXor: "^",
    ast.LShift: "<<",
    ast.RShift: ">>",
    ast.MatMult: "@",
}
_CMP_SYMBOLS: dict[type[ast.cmpop], str] = {
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Eq: "==",
    ast.NotEq: "!=",
    ast.Is: "is",
    ast.IsNot: "is not",
    ast.In: "in",
    ast.NotIn: "not in",
}


# --------------------------------------------------------------------------- 公共 dataclass


@dataclass(frozen=True)
class Evaluation:
    """一次求值结果；三个数组等长、均为新分配的 ndarray。

    - ``values``：condition 为 bool；price 为 float64（未就绪/非法为中性 0.0）。
    - ``nonfinite``：bool；仅对 ``ready`` 行，标记算术非有限（含 price 的 ≤0/NaN/Inf）。
    - ``ready``：bool；``row_index >= lookback``。
    """

    values: np.ndarray
    nonfinite: np.ndarray
    ready: np.ndarray


@dataclass(frozen=True)
class ParsedExpression:
    """已校验、可重复求值的表达式。

    ``kind`` 为 ``"condition"`` 或 ``"price"``；``lookback`` 是首个 ready 的 0 基
    行索引；``required_columns`` 为按字典序去重后的被引用列名。
    ``path`` 与编译计划作为非 dataclass 字段挂在实例上（不出现在字段列表/repr/
    相等性中），因此运行时错误也能带出解析时的原始 path。
    """

    source: str
    kind: str
    lookback: int
    required_columns: tuple[str, ...]

    def evaluate(
        self, columns: Mapping[str, Any], *, length: int | None = None
    ) -> Evaluation:
        """对列求值；纯函数、不修改入参、返回新数组。"""
        path = getattr(self, "_path", "expression")
        label = "price 表达式" if self.kind == "price" else "条件表达式"
        source = self.source

        def fail(detail: str) -> NoReturn:
            raise ValueError(f"{path}: 表达式 {source!r}（{label}）：{detail}")

        plan = getattr(self, "_plan", None)
        if plan is None:
            # 仅用于手工构造的 ParsedExpression；parse_* 返回的实例已带编译计划。
            if self.kind not in ("condition", "price"):
                fail(f"未知 kind {self.kind!r}（仅允许 'condition' 或 'price'）")
            mode = "price" if self.kind == "price" else "entry"
            plan = _compile_source(source, mode=mode, kind=self.kind, path=path)

        if not isinstance(columns, Mapping):
            fail(
                "columns 必须是 Mapping（列名 -> 数值标量 / 一维 numpy 数组 / "
                f"pandas.Series）；实际为 {type(columns).__name__}"
            )

        required = tuple(sorted(plan.columns))
        missing = [name for name in required if name not in columns]
        if missing:
            fail(f"缺少必需列 {missing!r}；表达式需要的列：{list(required)}")

        if length is not None:
            target = _check_length(length, fail)
        else:
            target = None
            for name in required:
                hint = _length_hint(columns[name])
                if hint is not None:
                    target = hint
                    break
            if target is None:
                # 常量表达式/纯标量列：若无显式 length，可从未引用的数组列推断行数。
                for raw in columns.values():
                    hint = _length_hint(raw)
                    if hint is not None:
                        target = hint
                        break
            if target is None:
                fail(
                    "表达式为常量或所有引用列均为标量，无法推断行数；"
                    "请显式传入 length（行数）"
                )

        assert target is not None  # for type checkers; runtime guaranteed above

        env: dict[str, np.ndarray] = {}
        for name in required:
            env[name] = _coerce_column(columns[name], target, name, fail)

        ready = np.arange(target, dtype=np.int64) >= int(plan.lookback)

        # 原始缺失：只看 ready 行；硬失败、点名列/首个索引。
        for name in required:
            arr = env[name]
            bad_raw = (~np.isfinite(arr)) & ready
            if bool(bad_raw.any()):
                idx = int(np.flatnonzero(bad_raw)[0])
                state_note = ""
                if name in ("entry_price", "holding_days"):
                    state_note = (
                        "；退出用持仓状态列 entry_price/holding_days 必须有限，"
                        "不使用 nonfinite 宽限"
                    )
                fail(
                    f"必需列 {name!r} 在 ready 行出现原始缺失/非有限值（NaN/Inf），"
                    f"首个索引 {idx}；原始缺失为硬失败，不能静默当 False（非算术非有限）"
                    f"{state_note}"
                )

        if target == 0:
            empty_bool = np.zeros(0, dtype=bool)
            values0 = (
                np.zeros(0, dtype=np.float64)
                if self.kind == "price"
                else np.zeros(0, dtype=bool)
            )
            return Evaluation(
                values=values0,
                nonfinite=empty_bool.copy(),
                ready=ready,
            )

        with np.errstate(all="ignore"):
            data, bad = _eval(plan, env, target)

        bad_arr = np.asarray(bad, dtype=bool)
        if self.kind == "condition":
            data_bool = np.asarray(data, dtype=bool)
            nonfinite = bad_arr & ready
            values = np.where(ready & ~nonfinite, data_bool, False).astype(
                np.bool_, copy=False
            )
            return Evaluation(values=values, nonfinite=nonfinite, ready=ready)

        data_float = np.asarray(data, dtype=np.float64)
        invalid = bad_arr | (~np.isfinite(data_float)) | (data_float <= 0.0)
        nonfinite = invalid & ready
        values = np.where(ready & ~invalid, data_float, 0.0).astype(
            np.float64, copy=False
        )
        return Evaluation(values=values, nonfinite=nonfinite, ready=ready)


# --------------------------------------------------------------------------- 内部编译节点


@dataclass(frozen=True)
class _Const:
    value: float | bool
    dtype: str
    lookback: int = 0
    columns: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class _Column:
    name: str
    dtype: str = "num"
    lookback: int = 0
    columns: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class _Unary:
    op: str
    operand: _Node
    dtype: str
    lookback: int
    columns: frozenset[str]


@dataclass(frozen=True)
class _Binary:
    op: str
    left: _Node
    right: _Node
    dtype: str
    lookback: int
    columns: frozenset[str]


@dataclass(frozen=True)
class _Compare:
    op: str
    left: _Node
    right: _Node
    lookback: int
    columns: frozenset[str]
    dtype: str = "bool"


@dataclass(frozen=True)
class _Call:
    name: str
    args: tuple[_Node, ...]
    n: int | None
    dtype: str
    lookback: int
    columns: frozenset[str]


_Node = _Const | _Column | _Unary | _Binary | _Compare | _Call


# --------------------------------------------------------------------------- 编译/校验


def _prepare_source(expr: Any, path: str) -> str:
    if not isinstance(expr, str):
        raise ValueError(
            f"{path}: 表达式必须是非空字符串，实际为 {type(expr).__name__}: {expr!r}"
        )
    source = expr.strip()
    if not source:
        raise ValueError(f"{path}: 表达式不能为空（原始表达式 {expr!r}）")
    return source


def _syntax_error(path: str, source: str, kind: str, detail: str) -> ValueError:
    label = "price 表达式" if kind == "price" else "条件表达式"
    return ValueError(f"{path}: 表达式 {source!r}（{label}）语法错误：{detail}")


class _Compiler:
    """AST -> 内部节点的单遍编译器；所有校验错误在此抛出 ValueError。"""

    def __init__(self, source: str, mode: str, path: str) -> None:
        self.source = source
        self.mode = mode
        self.path = path
        self.label = _MODE_LABEL[mode]

    # ---- 诊断辅助

    def _seg(self, node: ast.AST, limit: int = 80) -> str:
        try:
            segment = ast.get_source_segment(self.source, node)
        except Exception:
            segment = None
        if not segment:
            segment = type(node).__name__
        segment = " ".join(segment.split())
        if len(segment) > limit:
            segment = segment[:limit] + "…"
        return segment

    def fail(self, node: ast.AST | None, detail: str) -> NoReturn:
        pos = ""
        if node is not None:
            pos = (
                f" 第 {getattr(node, 'lineno', 1)} 行"
                f"第 {getattr(node, 'col_offset', 0) + 1} 列"
            )
        raise ValueError(
            f"{self.path}: 表达式 {self.source!r}（{self.label}）{pos}：{detail}"
        )

    # ---- 入口

    def compile(self, node: ast.AST) -> _Node:
        if self.mode == "price":
            self._price_gate(node)
        if isinstance(node, ast.Constant):
            return self._constant(node)
        if isinstance(node, ast.Name):
            return self._name(node)
        if isinstance(node, ast.BinOp):
            return self._binop(node)
        if isinstance(node, ast.UnaryOp):
            return self._unary(node)
        if isinstance(node, ast.Compare):
            return self._compare(node)
        if isinstance(node, ast.Call):
            return self._call(node)
        self._unsupported(node)

    # ---- price 模式先行门禁（给出面向 price 的清晰原因）

    def _price_gate(self, node: ast.AST) -> None:
        if isinstance(node, ast.Call):
            self.fail(
                node,
                "price 表达式不允许函数调用（ma/rsi/abs 等全部禁止，也不允许 "
                "high/low/close/volume/amount/市场列/持仓变量）；只允许 entry_price、"
                "open、prev_close、有限数字常量、+ - * /、一元正负与括号",
            )
        if isinstance(node, ast.Compare):
            self.fail(
                node,
                "price 表达式不允许比较运算；price 必须是数值表达式（entry_price、"
                "open、prev_close、有限数字常量、+ - * /、一元正负与括号），无未来函数",
            )
        if isinstance(node, ast.BoolOp):
            self.fail(
                node,
                "price 表达式不支持 Python 的 and/or；price 只能使用数值表达式"
                "（entry_price、open、prev_close、数字常量、+ - * /、一元正负与括号）",
            )
        if isinstance(node, ast.BinOp) and not isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            sym = _BINOP_SYMBOLS.get(type(node.op), type(node.op).__name__)
            self.fail(
                node,
                f"price 表达式只允许数值运算符 + - * /；不允许运算符 {sym!r}"
                "（无布尔/位运算、无 ** % // @）",
            )
        if isinstance(node, ast.UnaryOp) and not isinstance(
            node.op, (ast.UAdd, ast.USub)
        ):
            self.fail(
                node,
                "price 表达式不支持 ~ / not 等布尔运算；仅允许数值一元 + / - 与 "
                "+ - * /",
            )

    # ---- 各节点

    def _constant(self, node: ast.Constant) -> _Node:
        value = node.value
        if isinstance(value, bool):
            if self.mode == "price":
                self.fail(
                    node,
                    f"price 表达式不允许布尔常量 {value!r}；仅允许有限数字常量与数值运算",
                )
            return _Const(value=bool(value), dtype="bool")
        if isinstance(value, (int, float)):
            try:
                number = float(value)
            except (OverflowError, ValueError):
                self.fail(
                    node,
                    f"数值常量 {self._seg(node)!r} 超出 float64 范围；数值常量必须为有限值",
                )
            if not math.isfinite(number):
                self.fail(
                    node,
                    f"数值常量 {self._seg(node)!r} 必须为有限值（不允许 NaN/Inf/溢出常量）",
                )
            return _Const(value=number, dtype="num")
        self.fail(
            node,
            f"不支持的常量类型 {type(value).__name__}（段 {self._seg(node)!r}）；"
            "仅允许有限数字常量，布尔字面量仅可用于条件表达式",
        )

    def _name(self, node: ast.Name) -> _Node:
        name = node.id
        allowed = _MODE_COLUMNS[self.mode]
        if name in allowed:
            return _Column(
                name=name,
                dtype="num",
                lookback=1 if name == "prev_close" else 0,
                columns=frozenset({name}),
            )
        if self.mode == "price":
            hint = "；holding_days 仅允许用于 stop_loss 表达式" if name == "holding_days" else ""
            self.fail(
                node,
                f"price 表达式不允许列 {name!r}；仅允许 entry_price、open、prev_close"
                f"（其余行情/市场/持仓列一律禁止）{hint}",
            )
        if name in ("entry_price", "holding_days"):
            self.fail(
                node,
                f"列 {name!r} 仅允许在 stop_loss 表达式中使用，不能用于 entry/buy 条件；"
                f"允许的列：{', '.join(_ENTRY_COLUMNS)}",
            )
        allowed_list = (
            _STOP_LOSS_COLUMNS if self.mode == "stop_loss" else _ENTRY_COLUMNS
        )
        self.fail(
            node,
            f"未知列 {name!r}；允许的列：{', '.join(allowed_list)}",
        )

    def _binop(self, node: ast.BinOp) -> _Node:
        op = node.op
        sym = _BINOP_SYMBOLS.get(type(op), type(op).__name__)
        if isinstance(op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left = self.compile(node.left)
            right = self.compile(node.right)
            if left.dtype != "num":
                self.fail(
                    node.left,
                    f"运算符 {sym!r} 的左侧必须为数值表达式，实际为布尔表达式"
                    "（布尔结果不能当数字参与算术；逻辑组合请用 & | ~）",
                )
            if right.dtype != "num":
                self.fail(
                    node.right,
                    f"运算符 {sym!r} 的右侧必须为数值表达式，实际为布尔表达式"
                    "（布尔结果不能当数字参与算术；逻辑组合请用 & | ~）",
                )
            return _Binary(
                op=sym,
                left=left,
                right=right,
                dtype="num",
                lookback=max(left.lookback, right.lookback),
                columns=left.columns | right.columns,
            )
        if isinstance(op, (ast.BitAnd, ast.BitOr)):
            left = self.compile(node.left)
            right = self.compile(node.right)
            hint = (
                "比较式请显式加括号，例如 "
                f"(close > open) {sym} (volume > 0)；& | 只接受布尔操作数"
            )
            if left.dtype != "bool":
                self.fail(
                    node.left,
                    f"布尔运算符 {sym!r} 的左侧必须是布尔表达式，实际为数值表达式"
                    f"（数值不能做 & |）；{hint}",
                )
            if right.dtype != "bool":
                self.fail(
                    node.right,
                    f"布尔运算符 {sym!r} 的右侧必须是布尔表达式，实际为数值表达式"
                    f"（数值不能做 & |）；{hint}",
                )
            return _Binary(
                op=sym,
                left=left,
                right=right,
                dtype="bool",
                lookback=max(left.lookback, right.lookback),
                columns=left.columns | right.columns,
            )
        self.fail(
            node,
            f"不允许运算符 {sym!r}；仅允许数值 + - * / 与布尔 & |"
            "（不支持 **、%、//、^、移位、@）",
        )

    def _unary(self, node: ast.UnaryOp) -> _Node:
        op = node.op
        operand = self.compile(node.operand)
        if isinstance(op, (ast.UAdd, ast.USub)):
            sym = "+" if isinstance(op, ast.UAdd) else "-"
            if operand.dtype != "num":
                self.fail(
                    node.operand,
                    f"一元运算符 {sym!r} 的操作数必须为数值表达式，实际为布尔表达式"
                    "（布尔值不能当数字）",
                )
            return _Unary(
                op=sym,
                operand=operand,
                dtype="num",
                lookback=operand.lookback,
                columns=operand.columns,
            )
        if isinstance(op, ast.Invert):
            if operand.dtype != "bool":
                self.fail(
                    node.operand,
                    "`~` 的操作数必须是布尔表达式，实际为数值表达式；"
                    "比较式请显式加括号，例如 ~(close > open)",
                )
            return _Unary(
                op="~",
                operand=operand,
                dtype="bool",
                lookback=operand.lookback,
                columns=operand.columns,
            )
        if isinstance(op, ast.Not):
            self.fail(
                node,
                "不支持 not；请使用 ~ 并给比较式加括号，例如 ~(close > open)",
            )
        self.fail(node, f"不支持的一元运算符 {type(op).__name__}")

    def _compare(self, node: ast.Compare) -> _Node:
        if len(node.ops) != 1:
            self.fail(
                node,
                "不支持链式比较（如 0 < close < 10）；请拆成显式括号的布尔组合，"
                "例如 ((close > 0) & (close < 10))",
            )
        op = node.ops[0]
        sym = _CMP_SYMBOLS.get(type(op), type(op).__name__)
        if not isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)):
            self.fail(
                node,
                f"不支持比较运算符 {sym!r}；仅允许 < <= > >= == !=",
            )
        left = self.compile(node.left)
        right = self.compile(node.comparators[0])
        hint = (
            "；操作数必须为数值表达式，布尔表达式请用 & | ~ 组合，"
            "比较式参与 & | 时请显式加括号"
        )
        if left.dtype != "num":
            self.fail(
                node.left,
                f"比较运算符 {sym!r} 的左侧必须为数值表达式，实际为布尔表达式{hint}",
            )
        if right.dtype != "num":
            self.fail(
                node.comparators[0],
                f"比较运算符 {sym!r} 的右侧必须为数值表达式，实际为布尔表达式{hint}",
            )
        return _Compare(
            op=sym,
            left=left,
            right=right,
            lookback=max(left.lookback, right.lookback),
            columns=left.columns | right.columns,
        )

    def _call(self, node: ast.Call) -> _Node:
        func = node.func
        if not isinstance(func, ast.Name):
            self.fail(
                func,
                f"不支持函数调用形式（段 {self._seg(func)!r}）；仅允许直接调用白名单"
                "函数名，不允许属性/下标/表达式作为函数（不支持属性访问/下标访问）",
            )
        name = func.id
        if name not in _FUNCTION_SET:
            self.fail(
                func,
                f"未知函数 {name!r}；允许的函数：{', '.join(_FUNCTION_NAMES)}",
            )
        if node.keywords:
            self.fail(
                node,
                f"函数 {name!r} 不支持关键字参数，请使用位置参数",
            )
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                self.fail(
                    arg,
                    f"函数 {name!r} 的参数不允许 * 解包；请直接传位置参数",
                )
        args = node.args

        # ---- 窗口类：ma/ema/rsi/std/highest/lowest
        if name in _WINDOW_LIMITS or name == "std":
            if len(args) != 2:
                self.fail(
                    node,
                    f"函数 {name!r} 需要 2 个参数（x, n），实际收到 {len(args)} 个",
                )
            x = self.compile(args[0])
            if x.dtype != "num":
                self.fail(
                    args[0],
                    f"函数 {name!r} 的参数 x 必须为数值表达式，实际为布尔表达式",
                )
            if name == "std":
                lo, hi = 2, 1000
                extra = "；样本标准差要求 n≥2"
            else:
                lo, hi = _WINDOW_LIMITS[name]
                extra = ""
            n = self._window_arg(name, args[1], lo, hi, extra=extra)
            # ma/ema/std/highest/lowest 需要 n 根 bar（首值在 n-1）；
            # rsi 需要 n+1 根价格（n 个涨跌幅，首值在 n）。
            lookback = x.lookback + n if name == "rsi" else x.lookback + n - 1
            return _Call(
                name=name,
                args=(x,),
                n=n,
                dtype="num",
                lookback=lookback,
                columns=x.columns,
            )

        # ---- atr(n)：固定使用 high/low/prev_close
        if name == "atr":
            if len(args) != 1:
                self.fail(
                    node,
                    f"函数 'atr' 需要 1 个参数（n），实际收到 {len(args)} 个",
                )
            n = self._window_arg(name, args[0], 1, 1000, extra="")
            return _Call(
                name="atr",
                args=(),
                n=n,
                dtype="num",
                lookback=n,
                columns=frozenset({"high", "low", "prev_close"}),
            )

        # ---- shift(x, n)：n≥0，向后移
        if name == "shift":
            if len(args) != 2:
                self.fail(
                    node,
                    f"函数 'shift' 需要 2 个参数（x, n），实际收到 {len(args)} 个",
                )
            x = self.compile(args[0])
            if x.dtype != "num":
                self.fail(
                    args[0],
                    "函数 'shift' 的参数 x 必须为数值表达式，实际为布尔表达式",
                )
            n = self._window_arg("shift", args[1], 0, 1000, extra="", is_shift=True)
            return _Call(
                name="shift",
                args=(x,),
                n=n,
                dtype="num",
                lookback=x.lookback + n,
                columns=x.columns,
            )

        # ---- count(cond1, cond2, ...)
        if name == "count":
            if len(args) < 1:
                self.fail(
                    node,
                    f"函数 'count' 至少需要 1 个布尔表达式参数（实际收到 {len(args)} 个）",
                )
            compiled: list[_Node] = []
            cols: set[str] = set()
            lookback = 0
            for arg in args:
                c = self.compile(arg)
                if c.dtype != "bool":
                    self.fail(
                        arg,
                        "函数 'count' 的参数必须为布尔表达式（如 close > open）；"
                        "实际为数值表达式",
                    )
                compiled.append(c)
                cols.update(c.columns)
                lookback = max(lookback, c.lookback)
            return _Call(
                name="count",
                args=tuple(compiled),
                n=None,
                dtype="num",
                lookback=lookback,
                columns=frozenset(cols),
            )

        # ---- abs(x)
        if name == "abs":
            if len(args) != 1:
                self.fail(
                    node,
                    f"函数 'abs' 恰好需要 1 个数值参数（实际收到 {len(args)} 个）",
                )
            x = self.compile(args[0])
            if x.dtype != "num":
                self.fail(
                    args[0],
                    "函数 'abs' 的参数必须为数值表达式，实际为布尔表达式",
                )
            return _Call(
                name="abs",
                args=(x,),
                n=None,
                dtype="num",
                lookback=x.lookback,
                columns=x.columns,
            )

        # ---- min(a, b, ...) / max(a, b, ...)
        if name in ("min", "max"):
            if len(args) < 2:
                self.fail(
                    node,
                    f"函数 {name!r} 至少需要 2 个数值参数（实际收到 {len(args)} 个）",
                )
            compiled = []
            cols = set()
            lookback = 0
            for arg in args:
                c = self.compile(arg)
                if c.dtype != "num":
                    self.fail(
                        arg,
                        f"函数 {name!r} 的参数必须为数值表达式，实际为布尔表达式",
                    )
                compiled.append(c)
                cols.update(c.columns)
                lookback = max(lookback, c.lookback)
            return _Call(
                name=name,
                args=tuple(compiled),
                n=None,
                dtype="num",
                lookback=lookback,
                columns=frozenset(cols),
            )

        self.fail(func, f"未实现的函数 {name!r}")  # pragma: no cover - 白名单已穷尽

    def _window_arg(
        self,
        name: str,
        arg: ast.AST,
        lo: int,
        hi: int,
        *,
        extra: str = "",
        is_shift: bool = False,
    ) -> int:
        kind_desc = "位移" if is_shift else "窗口"
        if (
            isinstance(arg, ast.Constant)
            and isinstance(arg.value, int)
            and not isinstance(arg.value, bool)
        ):
            n = int(arg.value)
            if not (lo <= n <= hi):
                self.fail(
                    arg,
                    f"函数 {name!r} 的{kind_desc} n 必须在 {lo}..{hi} 范围内"
                    f"（实际为 {n}）{extra}",
                )
            return n
        self.fail(
            arg,
            f"函数 {name!r} 的{kind_desc} n 必须是 {lo}..{hi} 的整数常量"
            f"（不得为表达式、浮点或 bool）；实际为 {self._seg(arg)!r}{extra}",
        )

    def _unsupported(self, node: ast.AST) -> NoReturn:
        if isinstance(node, ast.Attribute):
            self.fail(
                node,
                f"不允许属性访问（段 {self._seg(node)!r}）；表达式只能使用白名单列、"
                "常量、运算符和白名单函数",
            )
        if isinstance(node, ast.Subscript):
            self.fail(
                node,
                f"不允许下标访问（段 {self._seg(node)!r}）；不支持索引/切片",
            )
        if isinstance(node, ast.Lambda):
            self.fail(node, "不允许 lambda 表达式或函数定义；仅允许白名单函数")
        if isinstance(
            node,
            (
                ast.List,
                ast.Tuple,
                ast.Set,
                ast.Dict,
                ast.ListComp,
                ast.SetComp,
                ast.DictComp,
                ast.GeneratorExp,
            ),
        ):
            self.fail(
                node,
                f"不允许列表/元组/集合/字典/推导式等容器语法（段 {self._seg(node)!r}）；"
                "函数参数请直接写位置参数，例如 count(close > open, volume > 0)",
            )
        if isinstance(node, ast.IfExp):
            self.fail(
                node,
                f"不允许条件表达式（段 {self._seg(node)!r}）；请使用布尔组合 & | "
                "或拆分为多条规则",
            )
        if isinstance(node, ast.NamedExpr):
            self.fail(node, "不允许赋值表达式（:=）")
        if isinstance(node, (ast.JoinedStr, ast.FormattedValue)):
            self.fail(node, "不支持 f-string 字符串；仅允许有限数字常量与白名单表达式")
        if isinstance(node, ast.Starred):
            self.fail(node, "不允许 * 解包；函数参数请直接写位置参数")
        if isinstance(node, ast.BoolOp):
            self.fail(
                node,
                "不支持 Python 的 and/or；请使用布尔运算符 & / | 并给比较式显式加括号，"
                "例如 (close > open) & (volume > 0)",
            )
        self.fail(
            node,
            f"不支持的语法节点 {type(node).__name__}（段 {self._seg(node)!r}）；"
            "表达式只允许白名单 AST 节点，禁止任意 Python 代码",
        )


def _compile_source(source: str, *, mode: str, kind: str, path: str) -> _Node:
    """解析并编译（source 已规范化）；返回内部计划节点。"""
    label = "price 表达式" if kind == "price" else "条件表达式"
    try:
        tree = ast.parse(source, mode="eval")
    except SyntaxError as exc:
        msg = getattr(exc, "msg", "无效语法")
        lineno = getattr(exc, "lineno", 1) or 1
        offset = getattr(exc, "offset", 0) or 0
        raise _syntax_error(
            path, source, kind, f"{msg}（第 {lineno} 行第 {offset} 列）"
        ) from None
    except (ValueError, RecursionError, MemoryError) as exc:
        raise _syntax_error(path, source, kind, str(exc)) from None

    compiler = _Compiler(source, mode=mode, path=path)
    root = compiler.compile(tree.body)
    if kind == "condition" and root.dtype != "bool":
        compiler.fail(
            tree.body,
            "条件表达式顶层必须求值为布尔值，实际为数值表达式；请使用比较"
            "（如 close > open）或布尔组合（& | ~，比较式加括号）",
        )
    if kind == "price" and root.dtype != "num":
        compiler.fail(tree.body, "price 表达式顶层必须求值为数值表达式")
    return root


def _parse(expr: Any, *, mode: str, kind: str, path: str) -> ParsedExpression:
    source = _prepare_source(expr, path)
    root = _compile_source(source, mode=mode, kind=kind, path=path)
    parsed = ParsedExpression(
        source=source,
        kind=kind,
        lookback=int(root.lookback),
        required_columns=tuple(sorted(root.columns)),
    )
    # 非 dataclass 字段：保留原始 path 与编译计划（不进 fields/repr/相等性）。
    object.__setattr__(parsed, "_path", path)
    object.__setattr__(parsed, "_plan", root)
    return parsed


def parse_entry_condition(expr: str, *, path: str = "expression") -> ParsedExpression:
    """解析 entry / buy 条件表达式；顶层必须为布尔值。"""
    return _parse(expr, mode="entry", kind="condition", path=path)


def parse_stop_loss(expr: str, *, path: str = "expression") -> ParsedExpression:
    """解析 stop_loss 条件表达式；额外允许 entry_price / holding_days。"""
    return _parse(expr, mode="stop_loss", kind="condition", path=path)


def parse_price(expr: str, *, path: str = "expression") -> ParsedExpression:
    """解析 close_condition / take_profit 的目标价表达式（§7.4 防未来）。"""
    return _parse(expr, mode="price", kind="price", path=path)


# --------------------------------------------------------------------------- 求值输入处理


def _check_length(length: Any, fail: Any) -> int:
    if isinstance(length, (bool, np.bool_)) or not isinstance(
        length, (int, np.integer)
    ):
        fail(
            "length 必须是非负整数（不得为 bool/浮点/字符串）；"
            f"实际为 {length!r}（{type(length).__name__}）"
        )
    value = int(length)
    if value < 0:
        fail(f"length 必须是非负整数（>=0）；实际为 {value}")
    return value


def _length_hint(raw: Any) -> int | None:
    """非标量列的行数提示；标量/不支持类型返回 None。"""
    if isinstance(raw, pd.Series):
        return int(len(raw))
    if isinstance(raw, np.ndarray):
        return int(raw.shape[0]) if raw.ndim >= 1 else None
    if isinstance(raw, (list, tuple)):
        return len(raw)
    return None


def _ndarray_to_float(
    raw: np.ndarray, name: str, fail: Any
) -> np.ndarray:
    kind = raw.dtype.kind
    if kind == "b":
        fail(f"列 {name!r} 必须为数值类型，不能为 bool/布尔数组（实际 dtype={raw.dtype}）")
    if kind not in "iufO":
        fail(
            f"列 {name!r} 必须为数值类型（int/float），不能为 {raw.dtype}"
            "（bool/字符串/复数/日期等不支持）"
        )
    try:
        arr = raw.astype(np.float64, copy=True)
    except (TypeError, ValueError, OverflowError) as exc:
        fail(f"列 {name!r} 无法转换为 float64 数值：{exc}")
    if arr.ndim != 1:
        fail(f"列 {name!r} 必须是一维数组；实际 ndim={arr.ndim}，形状 {raw.shape}")
    return arr


def _broadcast_scalar(raw: Any, target: int, name: str, fail: Any) -> np.ndarray:
    if isinstance(raw, (bool, np.bool_)):
        fail(f"列 {name!r} 必须为数值类型，不能为 bool/布尔值；实际为 {raw!r}")
    if isinstance(raw, (int, float, np.integer, np.floating)):
        try:
            scalar = float(raw)
        except (OverflowError, ValueError):
            fail(f"列 {name!r} 的标量值超出 float64 范围：{raw!r}")
        return np.full(target, scalar, dtype=np.float64)
    fail(
        f"列 {name!r} 的值必须是一维数值数组、pandas.Series 或数值标量；"
        f"实际为 {type(raw).__name__}: {raw!r}"
    )


def _coerce_column(raw: Any, target: int, name: str, fail: Any) -> np.ndarray:
    """把一列转为长度为 target 的独立 float64 数组（标量广播；不共享入参内存）。"""
    if isinstance(raw, pd.Series):
        if pd.api.types.is_bool_dtype(raw.dtype):
            fail(
                f"列 {name!r} 必须为数值类型，不能为 bool/布尔值；实际 dtype={raw.dtype}"
            )
        if not pd.api.types.is_numeric_dtype(raw.dtype):
            # 拒绝字符串等非数值 dtype（尤其是 pandas 3 的 str dtype 可能被
            # to_numpy(dtype=float64) 静默转成数字）；object 列逐个检查元素类型。
            if raw.dtype != object:
                fail(
                    f"列 {name!r} 必须为数值类型（int/float），不能为 {raw.dtype}"
                    "（bool/字符串/日期等不支持）"
                )
            for item in raw.tolist():
                is_missing = item is None or (
                    isinstance(item, (float, np.floating)) and math.isnan(float(item))
                )
                if isinstance(item, (bool, np.bool_)) or not (
                    is_missing
                    or isinstance(item, (int, float, np.integer, np.floating))
                ):
                    fail(
                        f"列 {name!r} 必须为数值类型（int/float），object 列中发现"
                        f"非数值元素 {item!r}（{type(item).__name__}）"
                    )
        try:
            arr = raw.to_numpy(dtype=np.float64, na_value=np.nan, copy=True)
        except (TypeError, ValueError, OverflowError) as exc:
            fail(
                f"列 {name!r} 无法转换为 float64 数值（dtype={raw.dtype}）：{exc}"
            )
        if arr.ndim != 1:
            fail(f"列 {name!r} 必须是一维数组；实际 ndim={arr.ndim}")
        if arr.shape[0] != target:
            fail(
                f"列 {name!r} 的长度 {arr.shape[0]} 与目标长度 {target} 不一致；"
                "请按列对齐（所有非标量引用列必须等长，可用 length 指定行数）"
            )
        return arr

    if isinstance(raw, np.ndarray):
        if raw.ndim == 0:
            return _broadcast_scalar(raw.item(), target, name, fail)
        if raw.ndim != 1:
            fail(
                f"列 {name!r} 必须是一维数值数组；实际 ndim={raw.ndim}，形状 {raw.shape}"
            )
        arr = _ndarray_to_float(raw, name, fail)
        if arr.shape[0] != target:
            fail(
                f"列 {name!r} 的长度 {arr.shape[0]} 与目标长度 {target} 不一致；"
                "请按列对齐（所有非标量引用列必须等长，可用 length 指定行数）"
            )
        return arr

    if isinstance(raw, (list, tuple)):
        try:
            arr0 = np.asarray(raw)
        except (TypeError, ValueError) as exc:
            fail(
                f"列 {name!r} 无法转换为数值数组（不支持嵌套/不规则列表）：{exc}"
            )
        if arr0.ndim == 0:
            return _broadcast_scalar(raw, target, name, fail)
        if arr0.ndim != 1:
            fail(
                f"列 {name!r} 必须是一维数值列表；实际 ndim={arr0.ndim}，形状 {arr0.shape}"
            )
        arr = _ndarray_to_float(arr0, name, fail)
        if arr.shape[0] != target:
            fail(
                f"列 {name!r} 的长度 {arr.shape[0]} 与目标长度 {target} 不一致；"
                "请按列对齐（所有非标量引用列必须等长，可用 length 指定行数）"
            )
        return arr

    return _broadcast_scalar(raw, target, name, fail)


# --------------------------------------------------------------------------- 指标实现（numpy/pandas，向量化且因果）


def _ma(x: np.ndarray, n: int) -> np.ndarray:
    return (
        pd.Series(x, dtype=np.float64)
        .rolling(window=n, min_periods=n)
        .mean()
        .to_numpy(dtype=np.float64)
    )


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    return (
        pd.Series(x, dtype=np.float64)
        .ewm(span=n, adjust=False, min_periods=n)
        .mean()
        .to_numpy(dtype=np.float64)
    )


def _std(x: np.ndarray, n: int) -> np.ndarray:
    return (
        pd.Series(x, dtype=np.float64)
        .rolling(window=n, min_periods=n)
        .std(ddof=1)
        .to_numpy(dtype=np.float64)
    )


def _highest(x: np.ndarray, n: int) -> np.ndarray:
    return (
        pd.Series(x, dtype=np.float64)
        .rolling(window=n, min_periods=n)
        .max()
        .to_numpy(dtype=np.float64)
    )


def _lowest(x: np.ndarray, n: int) -> np.ndarray:
    return (
        pd.Series(x, dtype=np.float64)
        .rolling(window=n, min_periods=n)
        .min()
        .to_numpy(dtype=np.float64)
    )


def _shift_float(x: np.ndarray, n: int) -> np.ndarray:
    m = x.shape[0]
    out = np.full(m, np.nan, dtype=np.float64)
    if n == 0:
        out[:] = x
    elif n < m:
        out[n:] = x[: m - n]
    return out


def _shift_bad(bad: np.ndarray, n: int) -> np.ndarray:
    m = bad.shape[0]
    out = np.zeros(m, dtype=bool)
    if n == 0:
        out[:] = bad
    elif n < m:
        out[n:] = bad[: m - n]
    return out


def _rsi_from_averages(avg_gain: np.ndarray, avg_loss: np.ndarray) -> np.ndarray:
    """由 Wilder 平均涨幅/跌幅得到 RSI（零亏损/全平确定值；不产生 NaN）。"""
    g = np.asarray(avg_gain, dtype=np.float64)
    l = np.asarray(avg_loss, dtype=np.float64)
    with np.errstate(all="ignore"):
        ratio = g / l
        regular = 100.0 - 100.0 / (1.0 + ratio)
        zero_loss = l == 0.0
        zero_gain = g == 0.0
        out = np.where(
            zero_loss & ~zero_gain,
            100.0,
            np.where(
                zero_loss & zero_gain,
                50.0,
                np.where(zero_gain & ~zero_loss, 0.0, regular),
            ),
        )
        out = np.where(np.isfinite(g) & np.isfinite(l), out, np.nan)
    return np.asarray(out, dtype=np.float64)


def _rsi(x: np.ndarray, n: int) -> np.ndarray:
    """经典 Wilder RSI：前 n 个涨跌幅简单均值作种子，之后 Wilder 平滑。"""
    m = x.shape[0]
    out = np.full(m, np.nan, dtype=np.float64)
    if m < 2:
        return out
    finite = np.isfinite(x)
    if not bool(finite.any()):
        return out
    first = int(np.flatnonzero(finite)[0])
    with np.errstate(all="ignore"):
        if bool(finite[first:].all()):
            # 快速路径：首个有限值之后全有限（正常行情的 close / prev_close 均走这里）
            s = first + n
            if s >= m:
                return out
            delta = np.diff(x[first:])
            gain = np.maximum(delta, 0.0)
            loss = np.maximum(-delta, 0.0)
            if gain.shape[0] < n:
                return out
            seed_g = float(np.mean(gain[:n]))
            seed_l = float(np.mean(loss[:n]))
            if not (math.isfinite(seed_g) and math.isfinite(seed_l)):
                return out
            count = gain.shape[0] - n + 1
            g_suffix = np.empty(count, dtype=np.float64)
            l_suffix = np.empty(count, dtype=np.float64)
            g_suffix[0] = seed_g
            l_suffix[0] = seed_l
            g_suffix[1:] = gain[n:]
            l_suffix[1:] = loss[n:]
            alpha = 1.0 / n
            avg_g = (
                pd.Series(g_suffix, dtype=np.float64)
                .ewm(alpha=alpha, adjust=False, min_periods=1)
                .mean()
                .to_numpy(dtype=np.float64)
            )
            avg_l = (
                pd.Series(l_suffix, dtype=np.float64)
                .ewm(alpha=alpha, adjust=False, min_periods=1)
                .mean()
                .to_numpy(dtype=np.float64)
            )
            out[s:] = _rsi_from_averages(avg_g, avg_l)
            return out

        # 回退路径：预热区含中间缺失时逐行重置，直到重新积累 n 个有效涨跌幅。
        buf_g: list[float] = []
        buf_l: list[float] = []
        seeded = False
        avg_gain = 0.0
        avg_loss = 0.0
        prev: float | None = None
        for i in range(m):
            xi = float(x[i])
            if not math.isfinite(xi):
                prev = None
                buf_g.clear()
                buf_l.clear()
                seeded = False
                continue
            if prev is None:
                prev = xi
                continue
            delta = xi - prev
            prev = xi
            if not math.isfinite(delta):
                buf_g.clear()
                buf_l.clear()
                seeded = False
                prev = None
                continue
            gain_i = delta if delta > 0.0 else 0.0
            loss_i = -delta if delta < 0.0 else 0.0
            if not seeded:
                buf_g.append(gain_i)
                buf_l.append(loss_i)
                if len(buf_g) == n:
                    avg_gain = math.fsum(buf_g) / n
                    avg_loss = math.fsum(buf_l) / n
                    seeded = True
                    out[i] = _rsi_from_averages(
                        np.array([avg_gain]), np.array([avg_loss])
                    )[0]
            else:
                avg_gain = (avg_gain * (n - 1) + gain_i) / n
                avg_loss = (avg_loss * (n - 1) + loss_i) / n
                out[i] = _rsi_from_averages(
                    np.array([avg_gain]), np.array([avg_loss])
                )[0]
        return out


def _atr(
    high: np.ndarray, low: np.ndarray, prev_close: np.ndarray, n: int
) -> np.ndarray:
    """Wilder ATR：TR 自 index 1 起；前 n 个 TR 简单均值作种子，之后 Wilder 平滑。"""
    m = high.shape[0]
    out = np.full(m, np.nan, dtype=np.float64)
    if m < 2:
        return out
    finite_inputs = np.isfinite(high) & np.isfinite(low) & np.isfinite(prev_close)
    with np.errstate(all="ignore"):
        if bool(finite_inputs[1:].all()):
            if m <= n:
                return out
            tr = np.maximum.reduce(
                [
                    high[1:] - low[1:],
                    np.abs(high[1:] - prev_close[1:]),
                    np.abs(low[1:] - prev_close[1:]),
                ]
            )
            if bool(np.isfinite(tr).all()):
                seed = float(np.mean(tr[:n]))
                if math.isfinite(seed):
                    suffix = np.empty(m - n, dtype=np.float64)
                    suffix[0] = seed
                    suffix[1:] = tr[n:]
                    out[n:] = (
                        pd.Series(suffix, dtype=np.float64)
                        .ewm(alpha=1.0 / n, adjust=False, min_periods=1)
                        .mean()
                        .to_numpy(dtype=np.float64)
                    )
                    return out

        # 回退路径：中间缺失/溢出的 TR 使序列重置，之后重新积累 n 个有效 TR。
        buf: list[float] = []
        seeded = False
        avg = 0.0
        for i in range(1, m):
            hi = float(high[i])
            lo = float(low[i])
            pc = float(prev_close[i])
            if not (math.isfinite(hi) and math.isfinite(lo) and math.isfinite(pc)):
                buf.clear()
                seeded = False
                continue
            tri = max(hi - lo, abs(hi - pc), abs(lo - pc))
            if not math.isfinite(tri):
                buf.clear()
                seeded = False
                continue
            if not seeded:
                buf.append(tri)
                if len(buf) == n:
                    avg = math.fsum(buf) / n
                    seeded = True
                    out[i] = avg
            else:
                avg = (avg * (n - 1) + tri) / n
                out[i] = avg
        return out


# --------------------------------------------------------------------------- 递归求值


def _eval(
    node: _Node, env: Mapping[str, np.ndarray], length: int
) -> tuple[np.ndarray, np.ndarray]:
    """返回 (值数组, bad 掩码)。bad 是行内算术非有限（粘性传播）的 bool 数组。"""
    if isinstance(node, _Const):
        zeros = np.zeros(length, dtype=bool)
        if node.dtype == "bool":
            return np.full(length, bool(node.value), dtype=bool), zeros
        return np.full(length, float(node.value), dtype=np.float64), zeros

    if isinstance(node, _Column):
        data = env[node.name]
        return data, ~np.isfinite(data)

    if isinstance(node, _Unary):
        data, bad = _eval(node.operand, env, length)
        if node.op == "~":
            return np.logical_not(np.asarray(data, dtype=bool)), bad
        with np.errstate(all="ignore"):
            work = np.asarray(data, dtype=np.float64)
            out = np.negative(work) if node.op == "-" else np.positive(work)
            return out, bad | (~np.isfinite(out))

    if isinstance(node, _Binary):
        ldata, lbad = _eval(node.left, env, length)
        rdata, rbad = _eval(node.right, env, length)
        with np.errstate(all="ignore"):
            if node.op == "&":
                return np.logical_and(ldata, rdata), lbad | rbad
            if node.op == "|":
                return np.logical_or(ldata, rdata), lbad | rbad
            a = np.asarray(ldata, dtype=np.float64)
            b = np.asarray(rdata, dtype=np.float64)
            if node.op == "+":
                out = a + b
            elif node.op == "-":
                out = a - b
            elif node.op == "*":
                out = a * b
            elif node.op == "/":
                out = a / b
            else:  # pragma: no cover - 编译器已限制
                raise AssertionError(f"未知二元运算符 {node.op!r}")
            return out, lbad | rbad | (~np.isfinite(out))

    if isinstance(node, _Compare):
        ldata, lbad = _eval(node.left, env, length)
        rdata, rbad = _eval(node.right, env, length)
        with np.errstate(all="ignore"):
            a = np.asarray(ldata, dtype=np.float64)
            b = np.asarray(rdata, dtype=np.float64)
            if node.op == "<":
                out = np.less(a, b)
            elif node.op == "<=":
                out = np.less_equal(a, b)
            elif node.op == ">":
                out = np.greater(a, b)
            elif node.op == ">=":
                out = np.greater_equal(a, b)
            elif node.op == "==":
                out = np.equal(a, b)
            elif node.op == "!=":
                out = np.not_equal(a, b)
            else:  # pragma: no cover - 编译器已限制
                raise AssertionError(f"未知比较运算符 {node.op!r}")
            bad = lbad | rbad | (~np.isfinite(a)) | (~np.isfinite(b))
            return out, bad

    if isinstance(node, _Call):
        return _eval_call(node, env, length)

    raise AssertionError(f"未知编译节点 {type(node).__name__}")  # pragma: no cover


def _eval_call(
    node: _Call, env: Mapping[str, np.ndarray], length: int
) -> tuple[np.ndarray, np.ndarray]:
    name = node.name
    with np.errstate(all="ignore"):
        if name == "atr":
            high = np.asarray(env["high"], dtype=np.float64)
            low = np.asarray(env["low"], dtype=np.float64)
            prev_close = np.asarray(env["prev_close"], dtype=np.float64)
            out = _atr(high, low, prev_close, int(node.n))
            bad = (
                (~np.isfinite(high))
                | (~np.isfinite(low))
                | (~np.isfinite(prev_close))
                | (~np.isfinite(out))
            )
            return out, bad

        evaluated = [_eval(arg, env, length) for arg in node.args]
        datas = [item[0] for item in evaluated]
        bads = [item[1] for item in evaluated]

        if name == "count":
            total = np.zeros(length, dtype=np.int64)
            bad = np.zeros(length, dtype=bool)
            for data, child_bad in zip(datas, bads):
                total = total + np.asarray(data, dtype=bool).astype(np.int64)
                bad = bad | child_bad
            return total, bad

        if name == "abs":
            work = np.asarray(datas[0], dtype=np.float64)
            out = np.abs(work)
            return out, bads[0] | (~np.isfinite(out))

        if name in ("min", "max"):
            arrays = [np.asarray(data, dtype=np.float64) for data in datas]
            stack = np.stack(arrays, axis=0)
            if name == "min":
                out = np.minimum.reduce(stack, axis=0)
            else:
                out = np.maximum.reduce(stack, axis=0)
            bad = np.zeros(length, dtype=bool)
            for child_bad in bads:
                bad = bad | child_bad
            return out, bad | (~np.isfinite(out))

        x = np.asarray(datas[0], dtype=np.float64)
        child_bad = bads[0]
        n = int(node.n)
        if name == "ma":
            out = _ma(x, n)
        elif name == "ema":
            out = _ema(x, n)
        elif name == "std":
            out = _std(x, n)
        elif name == "highest":
            out = _highest(x, n)
        elif name == "lowest":
            out = _lowest(x, n)
        elif name == "rsi":
            out = _rsi(x, n)
        elif name == "shift":
            out = _shift_float(x, n)
            shifted_bad = _shift_bad(np.asarray(child_bad, dtype=bool), n)
            return out, shifted_bad | (~np.isfinite(out))
        else:  # pragma: no cover - 编译器已限制
            raise AssertionError(f"未实现的函数 {name!r}")
        return out, child_bad | (~np.isfinite(out))
