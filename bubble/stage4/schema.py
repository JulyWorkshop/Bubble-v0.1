"""Stage 4 stage v2 机器文件 schema / 严格校验（设计 §5、§7.1–§7.4；Task 2）。

本模块只做一件事：把 ``stages/generated/<stage_id>.stage.json`` 形式的
stage v2 字典或文件，校验并加载为不可变的 ``StageSpec``。表达式本身交给
``bubble.stage4.expr`` 做 AST 白名单、列/函数权限与 price 防未来校验；本模块
绝不执行任何用户代码、不写文件、不实现覆盖/保存逻辑。

公共接口
--------
``PriceRule(direction, price)``
    ``close_condition`` / ``take_profit`` 的价格规则；``direction`` 为
    ``"up"``/``"down"``（``take_profit`` 只允许 ``"up"``）。
``StageSpec``
    校验通过后的不可变 stage 规格；字段名与任务接口一致。
``StageValidationError``
    ``ValueError`` 子类；``errors`` 是 ``({"path": ..., "message": ...}, ...)``。
    ``str(exc)`` 含错误数量、可读的 ``stage_id``、来源上下文（``path`` 参数或
    文件路径）与逐条 ``相对 JSON 路径: 消息``。
``validate_stage_dict(data, *, path="stage")``
    返回错误列表（合法为 ``[]``）；不抛校验错误、不写文件。
``load_stage_dict(data, *, path="<memory>", expected_stage_id=None)``
    校验并返回 ``StageSpec``；有错抛 ``StageValidationError``。
``load_stage_file(path)``
    只读取 ``*.stage.json`` 文件；文件名（去掉该后缀）必须等于 JSON
    ``stage_id``。JSON/UTF-8/扩展名/重复键等错误统一抛
    ``StageValidationError``；文件不存在或不可读的 ``OSError`` 原样抛出。

错误路径约定（2026-12-21 Lead 裁定）
------------------------------------
``.errors[].path`` 是可直接用于修改 JSON 的**相对路径**，不是文件路径：

- 顶层字段/缺键/未知键：``name``、``close_condition``、``entry_timing``；
- 条件列表元素：``open_condition[0]``、``buy_condition[1]``、
  ``stop_loss[2]``（传入 expr 的 ``path`` 同此相对路径）；
- 价格规则嵌套字段：``close_condition.direction``、``close_condition.price``、
  ``take_profit.direction``、``take_profit.price``，未知键如
  ``take_profit.note``；
- 整个对象/文件级错误（非 Mapping、非法 JSON、非对象 JSON、错误扩展名、
  非法 UTF-8、NaN/Infinity 常量等）：``$``。

``path`` 关键字参数只作为来源上下文进入 ``str(exc)``（例如 ``<memory>`` 或
文件路径），不参与 ``.errors[].path``。``validate_stage_dict`` 不抛异常，故
其 ``path`` 仅为接口对称保留、不影响返回结构。expr 错误消息自带相对字段路径
与原始表达式；``str(exc)`` 的逐条格式化会避免重复前缀，但 ``errors[].message``
保留完整原文，便于程序单独展示。

严格性要点
----------
- 顶层键恰好为 ``schema_version, stage_id, name, [description],
  open_condition, buy_condition, stop_loss, close_condition, take_profit``；
  未知键、缺键逐项报错；``description`` 可省略（默认 ``""``）。
- ``schema_version`` 必须是整数 ``1``（bool 不算 int；不接受浮点/字符串）。
- ``stage_id`` 匹配 ``^[a-z][a-z0-9_]{1,63}$``（总长 2–64，ASCII 小写）。
- ``name`` 为非空、非仅空白的字符串，长度 1..100；``description`` 为字符串，
  长度 ≤2000（可为空）。
- 三个条件列表必须是非空 ``list[str]``；空字符串/空白、非字符串元素、语法错误、
  非布尔顶层、权限/列/函数/括号/链式比较错误都由 expr 报出并精确到下标。
- ``close_condition`` / ``take_profit`` 必须是键恰好为 ``direction, price`` 的
  映射；``close_condition.direction`` ∈ {``up``, ``down``}；
  ``take_profit.direction`` 只能是 ``up``；``price`` 经 ``parse_price`` 校验
  （只允许 ``entry_price/open/prev_close`` + 有限数字常量 + 四则/一元正负）。
- 文件必须是 UTF-8（可带 BOM）；用严格 JSON 解析（拒绝 NaN/Infinity 常量），
  并检测任意层级的重复键（错误 path 指向重复键所在字段，后者按标准 JSON
  语义覆盖前者继续校验）。
- 错误累积：未知/缺键、各字段、各列表元素、嵌套字段尽量一次性收集；有错时不
  构造 ``StageSpec``。解析失败不写任何文件/不创建目录、不修改入参。

版本：Task 2（2026-12-21）初版。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from bubble.stage4.expr import (
    ParsedExpression,
    parse_entry_condition,
    parse_price,
    parse_stop_loss,
)

__all__ = [
    "PriceRule",
    "StageSpec",
    "StageValidationError",
    "validate_stage_dict",
    "load_stage_dict",
    "load_stage_file",
]


# --------------------------------------------------------------------------- 常量

_STAGE_FILE_SUFFIX = ".stage.json"
_STAGE_ID_PATTERN_TEXT = r"^[a-z][a-z0-9_]{1,63}$"
_STAGE_ID_RE = re.compile(r"[a-z][a-z0-9_]{1,63}")

_ALLOWED_TOP_LEVEL_KEYS: tuple[str, ...] = (
    "schema_version",
    "stage_id",
    "name",
    "description",
    "open_condition",
    "buy_condition",
    "stop_loss",
    "close_condition",
    "take_profit",
)
_REQUIRED_TOP_LEVEL_KEYS: tuple[str, ...] = tuple(
    key for key in _ALLOWED_TOP_LEVEL_KEYS if key != "description"
)
_ALLOWED_TOP_LEVEL_SET: frozenset[str] = frozenset(_ALLOWED_TOP_LEVEL_KEYS)
_ALLOWED_TOP_LEVEL_DISPLAY = (
    "schema_version, stage_id, name, description（可选）, open_condition, "
    "buy_condition, stop_loss, close_condition, take_profit"
)

_MAX_NAME_LENGTH = 100
_MAX_DESCRIPTION_LENGTH = 2000
_PRICE_RULE_KEYS: frozenset[str] = frozenset({"direction", "price"})

_ExprParser = Callable[..., ParsedExpression]
_ConditionParser = tuple[str, _ExprParser]
_CONDITION_FIELDS: tuple[_ConditionParser, ...] = (
    ("open_condition", parse_entry_condition),
    ("buy_condition", parse_entry_condition),
    ("stop_loss", parse_stop_loss),
)


# --------------------------------------------------------------------------- 公共 dataclass / 异常


@dataclass(frozen=True)
class PriceRule:
    """``close_condition`` / ``take_profit`` 的单条价格触发规则。"""

    direction: str
    price: ParsedExpression


@dataclass(frozen=True)
class StageSpec:
    """已通过严格校验的 stage v2 规格（不可变）。

    JSON 字段与 dataclass 字段的对应：``open_condition`` → ``open_conditions``，
    ``buy_condition`` → ``buy_conditions``；其余同名。所有表达式为
    ``expr.ParsedExpression``，元组顺序与 JSON 列表一致。
    """

    schema_version: int
    stage_id: str
    name: str
    description: str
    open_conditions: tuple[ParsedExpression, ...]
    buy_conditions: tuple[ParsedExpression, ...]
    stop_loss: tuple[ParsedExpression, ...]
    close_condition: PriceRule
    take_profit: PriceRule


def _format_validation_error(
    errors: tuple[dict[str, str], ...],
    *,
    stage_id: str | None,
    context: str | None,
) -> str:
    parts: list[str] = [f"{len(errors)} 项错误"]
    if stage_id is not None:
        parts.append(f"stage_id={stage_id!r}")
    if context is not None:
        parts.append(f"来源={context}")
    lines: list[str] = ["Stage v2 校验失败（" + "；".join(parts) + "）："]
    for err in errors:
        err_path = err["path"]
        message = err["message"]
        prefix = f"{err_path}: "
        if message.startswith(prefix):
            message = message[len(prefix) :]
        lines.append(f"- {err_path}: {message}")
    return "\n".join(lines)


class StageValidationError(ValueError):
    """stage v2 校验失败；``errors`` 为 ``({"path","message"}, ...)`` 元组。

    ``path`` 是可选来源上下文（``<memory>``/文件路径），仅用于 ``str(exc)``；
    每个错误的 ``path`` 始终是相对 JSON 路径（根级错误为 ``$``）。
    ``stage_id`` 是能读到的原始 stage_id（若存在且为非空字符串），便于 CLI/
    报告标注；不存在时为 ``None``。
    """

    errors: tuple[dict[str, str], ...]

    def __init__(
        self,
        errors: Iterable[Mapping[str, str]],
        *,
        stage_id: str | None = None,
        path: str | None = None,
    ) -> None:
        normalized: list[dict[str, str]] = []
        for item in errors:
            if not isinstance(item, Mapping):
                raise TypeError(
                    "StageValidationError.errors 的元素必须是 Mapping；"
                    f"实际为 {type(item).__name__}"
                )
            try:
                err_path = item["path"]
                err_message = item["message"]
            except KeyError as exc:
                raise TypeError(
                    "StageValidationError 每条错误必须包含 path 与 message 键"
                ) from exc
            normalized.append({"path": str(err_path), "message": str(err_message)})
        self.errors = tuple(normalized)
        self.stage_id = stage_id
        self.path = path
        self.source = path
        super().__init__(
            _format_validation_error(
                self.errors, stage_id=stage_id, context=path
            )
        )


# --------------------------------------------------------------------------- 内部小工具


def _brief(value: Any, *, limit: int = 120) -> str:
    """消息里的值摘要：保持 repr 原样（不折叠空白），过长截断。"""
    try:
        text = repr(value)
    except Exception:  # pragma: no cover - 防御异常 __repr__
        return f"<{type(value).__name__}>"
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


def _add_error(
    errors: list[dict[str, str]], path: str, message: str
) -> None:
    errors.append({"path": path, "message": message})


def _child_path(parent: str, key: str) -> str:
    return f"{parent}.{key}" if parent else key


def _stage_id_for_error(data: Any) -> str | None:
    """从（可能是坏数据的）输入里尽力读出可读的 stage_id，供异常标注。"""
    if not isinstance(data, Mapping):
        return None
    try:
        value = data.get("stage_id")
    except Exception:  # pragma: no cover - 防御异常 Mapping
        return None
    if isinstance(value, str) and value:
        return value
    return None


def _reject_json_constant(token: str) -> NoReturn:
    raise ValueError(
        f"JSON 不允许非有限常量 {token!r}（allow_nan=False；标准 JSON 不接受 "
        "NaN/Infinity/-Infinity）"
    )


class _JSONObjectPairs(list):
    """json object_pairs_hook 标记：保留原始键值对顺序以检测重复键。"""


def _convert_json(
    node: Any, path: str, errors: list[dict[str, str]]
) -> Any:
    """把 ``_JSONObjectPairs`` 递归转成 dict，同时收集任意层级的重复键错误。"""
    if isinstance(node, _JSONObjectPairs):
        obj: dict[str, Any] = {}
        seen: set[str] = set()
        for key, value in node:
            child = _child_path(path, key)
            if key in seen:
                _add_error(
                    errors,
                    child,
                    f"JSON 对象存在重复键 {key!r}；同一对象中每个键只能出现一次"
                    "（不允许重复键）",
                )
            else:
                seen.add(key)
            obj[key] = _convert_json(value, child, errors)
        return obj
    if isinstance(node, list):
        child_prefix = path if path else ""
        return [
            _convert_json(item, f"{child_prefix}[{index}]", errors)
            for index, item in enumerate(node)
        ]
    return node


# --------------------------------------------------------------------------- 字段校验器


def _validate_condition_list(
    data: Mapping[str, Any],
    field: str,
    parser: _ExprParser,
    errors: list[dict[str, str]],
) -> tuple[ParsedExpression, ...] | None:
    if field not in data:
        return None
    value = data[field]
    if not isinstance(value, list):
        _add_error(
            errors,
            field,
            f"{field} 必须是非空 list[str]（JSON 数组）表达式列表，不能是 "
            f"{type(value).__name__}（不接受 str/dict/tuple 等）；"
            f"实际为 {_brief(value)}",
        )
        return None
    if not value:
        _add_error(
            errors,
            field,
            f"{field} 不能为空列表；必须是非空 list[str]，至少需要一条表达式"
            "（五个条件全部必填且非空；需要 OR/组合时请在单条表达式内使用 "
            "|、& 或 count(...)）",
        )
        return None
    parsed: list[ParsedExpression] = []
    for index, item in enumerate(value):
        item_path = f"{field}[{index}]"
        if not isinstance(item, str):
            _add_error(
                errors,
                item_path,
                f"{field}[{index}] 必须是表达式字符串（str）；实际为 "
                f"{type(item).__name__}: {_brief(item)}",
            )
            continue
        try:
            parsed.append(parser(item, path=item_path))
        except ValueError as exc:
            # expr 的 ValueError 消息自带相对字段路径、原始表达式与位置/原因；
            # errors[].message 保留完整原文，str(exc) 格式化时去重前缀。
            _add_error(errors, item_path, str(exc))
    return tuple(parsed)


def _validate_price_rule(
    data: Mapping[str, Any],
    field: str,
    errors: list[dict[str, str]],
) -> PriceRule | None:
    if field not in data:
        return None
    value = data[field]
    if not isinstance(value, Mapping):
        _add_error(
            errors,
            field,
            f"{field} 必须是 JSON 对象（Mapping），且键恰好为 direction、price；"
            f"实际为 {type(value).__name__}: {_brief(value)}",
        )
        return None

    is_take_profit = field == "take_profit"
    allowed_directions = ("up",) if is_take_profit else ("up", "down")
    allowed_text = "'up'" if is_take_profit else "'up' 或 'down'"

    for key in value.keys():
        if key not in _PRICE_RULE_KEYS:
            _add_error(
                errors,
                _child_path(field, str(key)),
                f"{field} 存在未知字段 {key!r}；键必须恰好为 direction 与 price"
                "（不允许额外字段）",
            )

    direction: str | None = None
    parsed_price: ParsedExpression | None = None

    if "direction" not in value:
        _add_error(
            errors,
            f"{field}.direction",
            f"{field} 缺少必填字段 'direction'（允许值：{allowed_text}）",
        )
    else:
        direction_value = value["direction"]
        direction_path = f"{field}.direction"
        if not isinstance(direction_value, str):
            _add_error(
                errors,
                direction_path,
                f"{field}.direction 必须是字符串（允许值：{allowed_text}）；"
                f"实际为 {type(direction_value).__name__}: "
                f"{_brief(direction_value)}",
            )
        elif direction_value not in allowed_directions:
            if is_take_profit:
                _add_error(
                    errors,
                    direction_path,
                    "take_profit.direction 只允许 'up'（止盈只能向上触发）；"
                    f"实际为 {direction_value!r}",
                )
            else:
                _add_error(
                    errors,
                    direction_path,
                    "close_condition.direction 只能是 'up' 或 'down'；"
                    f"实际为 {direction_value!r}",
                )
        else:
            direction = direction_value

    if "price" not in value:
        _add_error(
            errors,
            f"{field}.price",
            f"{field} 缺少必填字段 'price'（价格表达式字符串；仅允许 entry_price、"
            "open、prev_close、有限数字常量、+ - * /、一元正负与括号）",
        )
    else:
        price_value = value["price"]
        price_path = f"{field}.price"
        if not isinstance(price_value, str):
            _add_error(
                errors,
                price_path,
                f"{field}.price 必须是价格表达式字符串（str）；实际为 "
                f"{type(price_value).__name__}: {_brief(price_value)}",
            )
        else:
            try:
                parsed_price = parse_price(price_value, path=price_path)
            except ValueError as exc:
                _add_error(errors, price_path, str(exc))

    if direction is not None and parsed_price is not None:
        return PriceRule(direction=direction, price=parsed_price)
    return None


# --------------------------------------------------------------------------- 核心校验


def _validate_core(
    data: Any,
    *,
    expected_stage_id: str | None = None,
    expected_from_filename: bool = False,
    initial_errors: Iterable[dict[str, str]] | None = None,
) -> tuple[list[dict[str, str]], StageSpec | None]:
    errors: list[dict[str, str]] = list(initial_errors or [])

    if not isinstance(data, Mapping):
        _add_error(
            errors,
            "$",
            "stage 必须是 JSON 对象（Mapping），允许的顶层键为 "
            f"{_ALLOWED_TOP_LEVEL_DISPLAY}；实际为 {type(data).__name__}: "
            f"{_brief(data)}",
        )
        return errors, None

    # 1) 顶层键严格白名单：未知键（按输入顺序）与缺键（按规范顺序）。
    for key in data.keys():
        if key not in _ALLOWED_TOP_LEVEL_SET:
            _add_error(
                errors,
                str(key),
                f"未知顶层字段 {key!r}；stage v2 顶层键必须恰好为 "
                f"{_ALLOWED_TOP_LEVEL_DISPLAY}（仅 description 可选，不允许 "
                "timing/代码/数据依赖等额外字段）",
            )
    for key in _REQUIRED_TOP_LEVEL_KEYS:
        if key not in data:
            _add_error(
                errors,
                key,
                f"缺少必填字段 {key!r}；stage v2 五个条件与元数据全部必填"
                f"（仅 description 可选），允许的顶层键为 "
                f"{_ALLOWED_TOP_LEVEL_DISPLAY}",
            )

    # 2) 各字段（按规范顺序），尽量全部累积。
    schema_version: int | None = None
    stage_id: str | None = None
    name: str | None = None
    description = ""

    if "schema_version" in data:
        version = data["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int):
            _add_error(
                errors,
                "schema_version",
                "schema_version 必须是整数 1（bool 不算 int，不接受浮点/字符串/"
                f"None）；实际为 {type(version).__name__}: {_brief(version)}",
            )
        elif version != 1:
            _add_error(
                errors,
                "schema_version",
                "schema_version 仅支持整数 1；"
                f"实际为 {type(version).__name__}: {version!r}",
            )
        else:
            schema_version = 1

    if "stage_id" in data:
        stage_id_value = data["stage_id"]
        if not isinstance(stage_id_value, str):
            _add_error(
                errors,
                "stage_id",
                "stage_id 必须是字符串（正则 "
                f"{_STAGE_ID_PATTERN_TEXT}：小写字母开头，总长 2–64，仅小写字母/"
                f"数字/下划线）；实际为 {type(stage_id_value).__name__}: "
                f"{_brief(stage_id_value)}",
            )
        else:
            if _STAGE_ID_RE.fullmatch(stage_id_value) is None:
                _add_error(
                    errors,
                    "stage_id",
                    f"stage_id 格式非法：{stage_id_value!r}；必须匹配正则 "
                    f"{_STAGE_ID_PATTERN_TEXT}（小写字母开头，总长 2–64，仅小写"
                    "字母、数字、下划线）",
                )
            else:
                stage_id = stage_id_value

            if (
                expected_stage_id is not None
                and stage_id_value != expected_stage_id
            ):
                if expected_from_filename:
                    mismatch_message = (
                        f"stage_id {stage_id_value!r} 与文件名要求的 "
                        f"{expected_stage_id!r} 不一致；文件名必须恰为 "
                        "'<stage_id>.stage.json'（即 "
                        f"{expected_stage_id}.stage.json）"
                    )
                else:
                    mismatch_message = (
                        f"stage_id {stage_id_value!r} 与 expected_stage_id "
                        f"期望的 {expected_stage_id!r} 不一致"
                    )
                _add_error(errors, "stage_id", mismatch_message)

    if "name" in data:
        name_value = data["name"]
        if not isinstance(name_value, str):
            _add_error(
                errors,
                "name",
                "name 必须是非空字符串（1–100 个字符，不能仅空白）；实际为 "
                f"{type(name_value).__name__}: {_brief(name_value)}",
            )
        elif not name_value.strip():
            _add_error(
                errors,
                "name",
                "name 不能为空或仅空白；必须是非空字符串（1–100 个字符）；"
                f"实际为 {name_value!r}",
            )
        elif len(name_value) > _MAX_NAME_LENGTH:
            _add_error(
                errors,
                "name",
                f"name 最长 {_MAX_NAME_LENGTH} 个字符；"
                f"实际为 {len(name_value)} 个字符",
            )
        else:
            name = name_value

    if "description" in data:
        description_value = data["description"]
        if not isinstance(description_value, str):
            _add_error(
                errors,
                "description",
                "description 必须是字符串（可为空，最多 "
                f"{_MAX_DESCRIPTION_LENGTH} 个字符）；实际为 "
                f"{type(description_value).__name__}: {_brief(description_value)}",
            )
        elif len(description_value) > _MAX_DESCRIPTION_LENGTH:
            _add_error(
                errors,
                "description",
                f"description 最长 {_MAX_DESCRIPTION_LENGTH} 个字符；"
                f"实际为 {len(description_value)} 个字符",
            )
        else:
            description = description_value

    open_conditions: tuple[ParsedExpression, ...] | None = None
    buy_conditions: tuple[ParsedExpression, ...] | None = None
    stop_loss: tuple[ParsedExpression, ...] | None = None
    for field, parser in _CONDITION_FIELDS:
        parsed_list = _validate_condition_list(data, field, parser, errors)
        if field == "open_condition":
            open_conditions = parsed_list
        elif field == "buy_condition":
            buy_conditions = parsed_list
        else:
            stop_loss = parsed_list

    close_condition = _validate_price_rule(data, "close_condition", errors)
    take_profit = _validate_price_rule(data, "take_profit", errors)

    if errors:
        return errors, None

    # 无错误 ⇒ 所有必填字段均有效且已解析（断言仅用于类型收窄）。
    assert schema_version == 1
    assert stage_id is not None
    assert name is not None
    assert open_conditions is not None
    assert buy_conditions is not None
    assert stop_loss is not None
    assert close_condition is not None
    assert take_profit is not None

    spec = StageSpec(
        schema_version=schema_version,
        stage_id=stage_id,
        name=name,
        description=description,
        open_conditions=open_conditions,
        buy_conditions=buy_conditions,
        stop_loss=stop_loss,
        close_condition=close_condition,
        take_profit=take_profit,
    )
    return [], spec


# --------------------------------------------------------------------------- 公共函数


def validate_stage_dict(
    data: Mapping[str, Any], *, path: str = "stage"
) -> list[dict[str, str]]:
    """校验 stage v2 字典，返回错误列表（合法为 ``[]``）；不抛校验错误。

    ``errors[].path`` 始终是相对 JSON 路径（根级错误为 ``$``）。``path`` 仅作为
    来源上下文标签保留（本函数不抛异常，故不出现在返回结构中）；``load_*``
    会把它写入 ``str(exc)``。非 Mapping 输入也归入错误列表（根路径 ``$``）。
    本函数不写文件、不修改入参、不执行任何表达式代码（仅调用 expr 的解析）。
    """
    del path  # 上下文仅由 load_* 的异常承载；errors[].path 永远相对 JSON。
    errors, _spec = _validate_core(data)
    return errors


def load_stage_dict(
    data: Mapping[str, Any],
    *,
    path: str = "<memory>",
    expected_stage_id: str | None = None,
) -> StageSpec:
    """校验并加载内存中的 stage v2 字典；有错抛 ``StageValidationError``。

    ``path`` 仅作为来源上下文进入 ``str(exc)``（默认 ``<memory>``），不进入
    ``errors[].path``。``expected_stage_id`` 非 None 时，若 JSON ``stage_id``
    为非空字符串且与之不同，追加一条 ``stage_id`` 路径的不一致错误（不阻止
    其它字段错误继续累积）。成功时返回独立、不可变的 ``StageSpec``；不写文件、
    不修改入参。
    """
    context = str(path)
    errors, spec = _validate_core(
        data, expected_stage_id=expected_stage_id, expected_from_filename=False
    )
    if errors:
        raise StageValidationError(
            errors, stage_id=_stage_id_for_error(data), path=context
        )
    assert spec is not None
    return spec


def load_stage_file(path: str | Path) -> StageSpec:
    """读取并校验 ``<stage_id>.stage.json``（UTF-8，可带 BOM）。

    - 先校验扩展名（必须是 ``.stage.json``，区分大小写），错误 path 为 ``$``；
      不读取错误后缀的文件。
    - 文件不存在/不可读的 ``OSError`` 原样抛出；非法 UTF-8、非法 JSON、
      NaN/Infinity 常量、重复键等统一抛 ``StageValidationError``。
    - 文件名去掉 ``.stage.json`` 后必须等于 JSON ``stage_id``（不一致错误 path
      为 ``stage_id``，消息点名文件名与 stage_id）；其余字段错误继续累积。
    - 来源上下文（文件路径字符串）只进入 ``str(exc)`` 与 ``exc.path``；
      ``errors[].path`` 仍是相对 JSON 路径（根级错误 ``$``）。
    - 只读文件、不写盘、不创建目录、不处理保存/覆盖逻辑。
    """
    if isinstance(path, Path):
        fs_path = path
        context = str(path)
    elif isinstance(path, str):
        fs_path = Path(path)
        context = path if path else "<empty path>"
    else:
        raise ValueError(
            f"path 必须是 str 或 Path；实际为 {type(path).__name__}: "
            f"{_brief(path)}"
        )

    filename = fs_path.name
    if not filename.endswith(_STAGE_FILE_SUFFIX):
        raise StageValidationError(
            [
                {
                    "path": "$",
                    "message": (
                        f"stage 文件扩展名必须为 {_STAGE_FILE_SUFFIX}（文件名格式 "
                        "<stage_id>.stage.json）；实际文件名 "
                        f"{filename!r}（路径 {context!r}）"
                    ),
                }
            ],
            path=context,
        )

    filename_stage_id = filename[: -len(_STAGE_FILE_SUFFIX)]

    try:
        text = fs_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise StageValidationError(
            [
                {
                    "path": "$",
                    "message": f"stage 文件不是合法 UTF-8 JSON：{exc}",
                }
            ],
            path=context,
        ) from None

    try:
        raw = json.loads(
            text,
            object_pairs_hook=_JSONObjectPairs,
            parse_constant=_reject_json_constant,
        )
    except json.JSONDecodeError as exc:
        raise StageValidationError(
            [
                {
                    "path": "$",
                    "message": (
                        f"不是合法 JSON：{exc.msg}（第 {exc.lineno} 行第 "
                        f"{exc.colno} 列）"
                    ),
                }
            ],
            path=context,
        ) from None
    except ValueError as exc:
        # _reject_json_constant（NaN/Infinity/-Infinity）。
        raise StageValidationError(
            [{"path": "$", "message": f"不是合法 JSON：{exc}"}],
            path=context,
        ) from None
    except RecursionError:
        raise StageValidationError(
            [
                {
                    "path": "$",
                    "message": "不是合法 JSON：JSON 嵌套层级过深",
                }
            ],
            path=context,
        ) from None

    duplicate_errors: list[dict[str, str]] = []
    data = _convert_json(raw, "", duplicate_errors)
    errors, spec = _validate_core(
        data,
        expected_stage_id=filename_stage_id,
        expected_from_filename=True,
        initial_errors=duplicate_errors,
    )
    if errors:
        raise StageValidationError(
            errors, stage_id=_stage_id_for_error(data), path=context
        )
    assert spec is not None
    return spec
