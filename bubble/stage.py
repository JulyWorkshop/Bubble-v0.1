"""Stage 规则配置：把 JSON 配置解析为撮合引擎消费的 ``StageConfig``。

字段（brief 指定，恰好 7 个）：
    entry_timing, exit_timing, open_condition, buy_condition,
    stop_loss, close_condition, take_profit

Stage 4 收盘成交迁移（用户 2026-12-21 21:25 决定）
--------------------------------------------------
成交时点枚举严格只有 ``收盘`` 一个值；旧成交时点语义已删除，
任何其它取值一律 ``ValueError``。``收盘`` 表示 T 日收盘后依据当日全部日线数据
评估信号、按 T 日收盘价成交（A 股盘后固定价格交易，允许信号依赖当日收盘价；
止损同样由收盘信号承担、按收盘价卖出；止盈仍按日内区间触发）。

``signal_depends_on_close`` 仍是显式声明契约：
``from_dict`` / ``from_json`` / ``load_stage_config`` 接受关键字参数
``signal_depends_on_close``，传入时必须为 bool；该声明只校验自身类型，
``True`` + ``收盘`` 合法，不再触发拒绝或回退其他成交时点。引擎
``run_backtest`` 强制调用方显式传入该布尔值（不从 ``stage`` / ``df`` 猜测）；
默认值 ``False`` 仅为兼容只含 7 个字段的简单 JSON 与旧测试夹具。

条件表达式是结构化数据（str/dict/list），第一版不支持自然语言解析，本层也
不静态猜测条件里引用了哪些价格字段。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

__all__ = [
    "StageConfig",
    "Timing",
    "TIMINGS",
    "REQUIRED_FIELDS",
    "load_stage_config",
]


class Timing(str, Enum):
    """成交时点枚举：仅保留 ``收盘``（Stage 4 收盘成交口径）。"""

    CLOSE = "收盘"


TIMINGS: tuple[str, ...] = tuple(t.value for t in Timing)

REQUIRED_FIELDS: tuple[str, ...] = (
    "entry_timing",
    "exit_timing",
    "open_condition",
    "buy_condition",
    "stop_loss",
    "close_condition",
    "take_profit",
)

_TIMING_FIELDS = ("entry_timing", "exit_timing")
_CONDITION_FIELDS = ("open_condition", "buy_condition", "close_condition")
_NUMERIC_FIELDS = ("stop_loss", "take_profit")


def _validated_timing(value: Any, field: str) -> str:
    """严格校验 timing：先做 ``isinstance(str)`` 类型守卫，再精确匹配枚举值。

    只接受本模块的 ``Timing`` 成员或普通字符串；拒绝不可哈希容器、异类
    ``Enum``、带自定义 ``__eq__`` 的对象等可能造成的误判。
    """
    raw = value.value if isinstance(value, Timing) else value
    if not isinstance(raw, str) or raw not in TIMINGS:
        raise ValueError(f"{field} 非法值 {value!r}；只允许 {TIMINGS[0]!r}")
    return raw


def _validated_field(name: str, value: Any) -> None:
    """校验非 timing 字段的 JSON 类型，异常时报错并指出字段名。

    条件为 str / dict / list（结构化表达式）；止损止盈为 int / float，
    并显式排除 bool（``isinstance(True, int)`` 为真，避免误判）。
    """
    if name in _CONDITION_FIELDS:
        if isinstance(value, bool) or not isinstance(value, (str, dict, list)):
            raise ValueError(
                f"{name} 类型非法：{type(value).__name__}；应为 str / dict / list"
            )
        return
    if name in _NUMERIC_FIELDS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"{name} 类型非法：{type(value).__name__}；应为 int / float"
            )
        return
    raise ValueError(f"未知字段：{name}")


@dataclass(frozen=True)
class StageConfig:
    """单个 stage 的交易规则；不可变，避免下游就地改写配置。"""

    entry_timing: Any
    exit_timing: Any
    open_condition: Any
    buy_condition: Any
    stop_loss: Any
    close_condition: Any
    take_profit: Any

    def __post_init__(self) -> None:
        for name in REQUIRED_FIELDS:
            value = getattr(self, name)
            if name in _TIMING_FIELDS:
                raw = _validated_timing(value, name)
                # Timing 枚举归一化为普通字符串，便于下游比较/序列化。
                if type(value) is not str:
                    object.__setattr__(self, name, raw)
            else:
                _validated_field(name, value)

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        signal_depends_on_close: bool = False,
    ) -> StageConfig:
        """由字典构造并校验。

        Args:
            data: JSON 对象，必须含 ``REQUIRED_FIELDS`` 全部 7 个键且值非
                ``None``；每个字段的类型必须合法（timing 为 ``收盘``，
                条件为 str/dict/list，止损止盈为 int/float）。额外键忽略。
            signal_depends_on_close: 信号是否依赖当日收盘价。传入时必须为
                bool；``True`` + ``收盘`` 合法（盘后固定价格交易），不再被拒
                或回退。默认 ``False`` 仅为兼容简单 7 字段 JSON。

        Raises:
            ValueError: 非映射输入、标志非 bool、缺字段或 null、字段类型
                异常、非法 timing（仅允许 收盘）。
        """
        if not isinstance(data, Mapping):
            raise ValueError("stage 配置必须是 JSON 对象（dict）")
        if not isinstance(signal_depends_on_close, bool):
            raise ValueError(
                "signal_depends_on_close 必须是 bool，收到 "
                f"{type(signal_depends_on_close).__name__}"
            )

        missing = [name for name in REQUIRED_FIELDS if data.get(name) is None]
        if missing:
            raise ValueError(f"缺少必填字段：{missing}")

        for name in REQUIRED_FIELDS:
            if name in _TIMING_FIELDS:
                _validated_timing(data[name], name)
            else:
                _validated_field(name, data[name])

        return cls(**{name: data[name] for name in REQUIRED_FIELDS})

    @classmethod
    def from_json(
        cls,
        source: str | Path,
        *,
        signal_depends_on_close: bool = False,
    ) -> StageConfig:
        """解析 JSON：``source`` 可为 JSON 文本或指向 .json 文件的路径。

        ``signal_depends_on_close`` 的声明校验语义同 ``from_dict``：必须为
        bool，``True`` + ``收盘`` 合法。
        """
        if not isinstance(source, (str, Path)):
            raise ValueError(
                f"source 必须是 JSON 文本或 Path，收到 {type(source).__name__}"
            )
        text = str(source)
        try:
            path = Path(text)
            if len(text) <= 4096 and path.is_file():
                text = path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            pass  # 不是路径（或无法访问），按 JSON 文本处理
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"stage 配置不是合法 JSON：{exc}") from exc
        return cls.from_dict(
            data, signal_depends_on_close=signal_depends_on_close
        )


def load_stage_config(
    path: str | Path,
    *,
    signal_depends_on_close: bool = False,
) -> StageConfig:
    """从 JSON 文件加载 stage 配置的便捷入口。

    ``signal_depends_on_close`` 必须为 bool（若传入）；``True`` + ``收盘``
    合法。成交时点不再因该标志改变。
    """
    return StageConfig.from_json(
        path, signal_depends_on_close=signal_depends_on_close
    )
