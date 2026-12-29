"""Stage v2 schema for Bubble v0.1.

Stage5's v2 is Stage4's v1 machine format plus a required top-level
``scenarios`` field (bull / oscillation / bear).  Expression validation is
delegated to the tested Stage4 validator; Stage4 itself is not modified.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from bubble.stage4.schema import StageSpec, StageValidationError
from bubble.stage4.schema import load_stage_dict as _load_v1
from bubble.stage4.schema import validate_stage_dict as _validate_v1

__all__ = [
    "SCENARIOS",
    "StageV2",
    "validate_stage_dict",
    "load_stage_dict",
    "load_stage_file",
]

SCENARIOS: tuple[str, ...] = ("bull", "oscillation", "bear")


@dataclass(frozen=True)
class StageV2:
    spec: StageSpec
    scenarios: tuple[str, ...]

    @property
    def stage_id(self) -> str:
        return self.spec.stage_id

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def description(self) -> str:
        return self.spec.description

    @property
    def schema_version(self) -> int:
        return 2


def _add(errors: list[dict[str, str]], path: str, message: str) -> None:
    errors.append({"path": path, "message": message})


def _v1_copy(data: Mapping[str, Any]) -> dict[str, Any]:
    copy = dict(data)
    copy["schema_version"] = 1
    copy.pop("scenarios", None)
    return copy


def validate_stage_dict(data: Any, *, path: str = "stage") -> list[dict[str, str]]:
    """Return all errors; never raises for invalid stage content."""
    if not isinstance(data, Mapping):
        return [{"path": "$", "message": f"stage 必须是 JSON 对象，实际为 {type(data).__name__}"}]
    errors: list[dict[str, str]] = []
    version = data.get("schema_version")
    if isinstance(version, bool) or version != 2:
        _add(errors, "schema_version", "schema_version 必须是整数 2（v0.1 只接受带 scenarios 的新格式）")

    scenarios = data.get("scenarios")
    if "scenarios" not in data:
        _add(errors, "scenarios", "缺少必填字段 scenarios（允许值：bull/oscillation/bear，非空数组）")
    elif not isinstance(scenarios, list):
        _add(errors, "scenarios", "scenarios 必须是非空数组，只允许 bull/oscillation/bear")
    elif not scenarios:
        _add(errors, "scenarios", "scenarios 不能为空；没有适用场景的 stage 不能运行")
    else:
        seen: dict[str, int] = {}
        for i, value in enumerate(scenarios):
            if not isinstance(value, str) or value not in SCENARIOS:
                _add(errors, f"scenarios[{i}]", f"scenarios[{i}] 必须是 bull/oscillation/bear 之一")
            elif value in seen:
                _add(errors, f"scenarios[{seen[value]}]", f"scenarios 中 {value!r} 重复")
            else:
                seen[value] = i
        if len(scenarios) == 0 and "scenarios" in data:
            pass

    errors.extend(_validate_v1(_v1_copy(data)))
    return errors


def load_stage_dict(data: Any, *, path: str = "<memory>") -> StageV2:
    errors = validate_stage_dict(data, path=path)
    if errors:
        stage_id = data.get("stage_id") if isinstance(data, Mapping) else None
        raise StageValidationError(
            errors,
            stage_id=str(stage_id) if isinstance(stage_id, str) else None,
            path=path,
        )
    spec = _load_v1(_v1_copy(data), path=path)
    scenarios = tuple(dict.fromkeys(str(v) for v in data["scenarios"]))
    return StageV2(spec=spec, scenarios=scenarios)


def load_stage_file(path: str | Path) -> StageV2:
    p = Path(path)
    if not p.name.endswith(".stage.json"):
        raise StageValidationError(
            [{"path": "$", "message": "stage 文件名必须以 .stage.json 结尾"}],
            path=str(p),
        )
    try:
        text = p.read_text(encoding="utf-8-sig")
    except OSError:
        raise
    except UnicodeDecodeError as exc:
        raise StageValidationError(
            [{"path": "$", "message": f"stage 文件必须是 UTF-8：{exc}"}], path=str(p)
        ) from exc
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        raise StageValidationError(
            [{"path": "$", "message": f"JSON 解析失败：{exc}"}], path=str(p)
        ) from exc
    if not isinstance(data, Mapping):
        raise StageValidationError(
            [{"path": "$", "message": "stage JSON 顶层必须是对象"}], path=str(p)
        )
    stage_id = data.get("stage_id")
    expected = p.name[: -len(".stage.json")]
    if isinstance(stage_id, str) and stage_id != expected:
        raise StageValidationError(
            [{"path": "stage_id", "message": f"stage_id={stage_id!r} 与文件名 {expected!r} 不一致"}],
            stage_id=stage_id, path=str(p),
        )
    return load_stage_dict(data, path=str(p))
