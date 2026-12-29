"""Global stage registry (sidecar metadata) for Bubble v0.1.

Stage files are shared; validation state, manual approval, category and
owner priority live in one global registry (no per-account copies).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from bubble.stage5 import universe
from bubble.stage5.schema import load_stage_file

__all__ = [
    "STATUSES", "StageEntry", "StageRegistry", "file_sha256", "pool_sha256",
]

STATUSES = ("unvalidated", "validated", "manual_approved")


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pool_sha256(boards: Iterable[str]) -> str:
    payload = ",".join(sorted(str(b) for b in boards))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class StageEntry:
    stage_id: str
    file: str
    stage_hash: str
    status: str = "unvalidated"
    category: str = "mid"
    priority: int = 100
    scenario_list: tuple[str, ...] = ()
    validation: dict[str, Any] | None = None
    manual_approval: dict[str, Any] | None = None
    imported_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["scenario_list"] = list(self.scenario_list)
        return d

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StageEntry":
        return cls(
            stage_id=str(data["stage_id"]),
            file=str(data["file"]),
            stage_hash=str(data["stage_hash"]),
            status=str(data.get("status", "unvalidated")),
            category=str(data.get("category", "mid")),
            priority=int(data.get("priority", 100)),
            scenario_list=tuple(data.get("scenario_list", ())),
            validation=data.get("validation"),
            manual_approval=data.get("manual_approval"),
            imported_at=str(data.get("imported_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )


class StageRegistry:
    """Single global registry under ``root/stage_registry.json``."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "stages").mkdir(exist_ok=True)
        self.path = self.root / "stage_registry.json"
        self._pool_boards: frozenset[str] = universe.DEFAULT_BOARDS
        self._entries: dict[str, StageEntry] = {}
        self._load()

    # ---------- persistence
    def _load(self) -> None:
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        boards = data.get("pool_boards", sorted(universe.DEFAULT_BOARDS))
        self._pool_boards = universe.validate_boards(boards)
        self._entries = {
            e["stage_id"]: StageEntry.from_dict(e) for e in data.get("entries", [])
        }

    def _save(self) -> None:
        payload = {
            "version": 1,
            "pool_boards": sorted(self._pool_boards),
            "pool_hash": self.pool_hash,
            "entries": [e.to_dict() for e in self.list_entries()],
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---------- pool
    @property
    def pool_boards(self) -> frozenset[str]:
        return self._pool_boards

    @property
    def pool_hash(self) -> str:
        return pool_sha256(self._pool_boards)

    def set_pool_boards(self, boards: Iterable[str]) -> None:
        chosen = universe.validate_boards(boards)
        if chosen == self._pool_boards:
            return
        self._pool_boards = chosen
        validation_root = self.root / "sim" / "validation"
        if validation_root.exists():
            shutil.rmtree(validation_root, ignore_errors=True)
            (validation_root).mkdir(parents=True, exist_ok=True)
        # 旧验证/人工特批绑定旧池；改池即失效。
        for e in self._entries.values():
            if e.status == "validated":
                e.status = "unvalidated"
                e.validation = None
                e.updated_at = _now()
            elif e.status == "manual_approved":
                e.status = "unvalidated"
                e.manual_approval = None
                e.updated_at = _now()
        self._save()

    # ---------- entries
    def list_entries(self) -> list[StageEntry]:
        return sorted(self._entries.values(), key=lambda e: (e.priority, e.stage_id))

    def get(self, stage_id: str) -> StageEntry:
        if stage_id not in self._entries:
            raise KeyError(stage_id)
        return self._entries[stage_id]

    def delete_stage(self, stage_id: str) -> StageEntry:
        """Remove a stage's JSON, registry entry and validation sub-ledger.

        Main-account trade history is intentionally kept for audit; callers
        must refuse deletion while the stage still owns/affects open positions.
        """
        e = self.get(stage_id)
        stage_path = (self.root / e.file).resolve()
        stages_dir = (self.root / "stages").resolve()
        if stages_dir not in stage_path.parents:
            raise ValueError(f"非法 stage 路径：{e.file}")
        try:
            stage_path.unlink()
        except FileNotFoundError:
            pass
        shutil.rmtree(self.root / "sim" / "validation" / stage_id, ignore_errors=True)
        self._entries.pop(stage_id, None)
        self._save()
        return e

    def _next_priority(self) -> int:
        return max((e.priority for e in self._entries.values()), default=0) + 10

    def import_stage(self, path: str | Path, *, overwrite: bool = False) -> StageEntry:
        src = Path(path)
        stage = load_stage_file(src)  # validates v2 + expressions
        stage_id = stage.stage_id
        if stage_id in self._entries and not overwrite:
            raise ValueError(f"stage {stage_id!r} 已存在；导入不会自动覆盖，请明确覆盖")
        if stage_id in self._entries:
            old = self._entries[stage_id]
            category, priority = old.category, old.priority
            # old validation ledger belongs to the old stage hash / pool; it
            # must never be reused to re-promote a changed stage.
            shutil.rmtree(self.root / "sim" / "validation" / stage_id, ignore_errors=True)
        else:
            category, priority = "mid", self._next_priority()
        dst = self.root / "stages" / f"{stage_id}.stage.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() != dst.resolve():
            tmp = dst.with_suffix(".json.tmp")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        now = _now()
        entry = StageEntry(
            stage_id=stage_id, file=str(dst.relative_to(self.root)),
            stage_hash=file_sha256(dst), status="unvalidated",
            category=category, priority=priority,
            scenario_list=stage.scenarios, imported_at=now, updated_at=now,
            validation=None, manual_approval=None,
        )
        self._entries[stage_id] = entry
        self._save()
        return entry

    def set_category(self, stage_id: str, category: str) -> StageEntry:
        e = self.get(stage_id)
        e.category = str(category)
        e.updated_at = _now()
        self._save()
        return e

    def set_priority(self, stage_id: str, priority: int) -> StageEntry:
        e = self.get(stage_id)
        e.priority = int(priority)
        e.updated_at = _now()
        self._save()
        return e

    def record_validation(self, stage_id: str, evidence: Mapping[str, Any]) -> StageEntry:
        e = self.get(stage_id)
        if evidence.get("stage_hash") != e.stage_hash:
            raise ValueError("验证 evidence 的 stage_hash 与当前文件不一致")
        if evidence.get("pool_hash") != self.pool_hash:
            raise ValueError("验证 evidence 的 pool_hash 与当前股票池不一致")
        e.status = "validated"
        e.validation = dict(evidence)
        e.manual_approval = None
        e.updated_at = _now()
        self._save()
        return e

    def mark_manual_approved(self, stage_id: str, reason: str) -> StageEntry:
        reason = str(reason).strip()
        if not reason:
            raise ValueError("人工特批必须填写原因")
        e = self.get(stage_id)
        now = _now()
        e.status = "manual_approved"
        e.manual_approval = {
            "at": now, "reason": reason, "stage_hash": e.stage_hash,
            "pool_hash": self.pool_hash,
        }
        e.updated_at = now
        self._save()
        return e

    def refresh_hash(self, stage_id: str) -> StageEntry:
        e = self.get(stage_id)
        path = self.root / e.file
        if not path.exists():
            raise FileNotFoundError(f"stage 文件不存在：{path}")
        new_hash = file_sha256(path)
        if new_hash != e.stage_hash:
            e.stage_hash = new_hash
            e.status = "unvalidated"
            e.validation = None
            e.manual_approval = None
            e.updated_at = _now()
            # Stage5's exit conditions are execution rules too; reload scenarios
            # so the Scenario filter cannot stay on the old file's values.
            try:
                new_stage = load_stage_file(path)
                e.scenario_list = tuple(new_stage.scenarios)
            except Exception:
                e.scenario_list = ()
            shutil.rmtree(self.root / "sim" / "validation" / stage_id, ignore_errors=True)
            self._save()
        return e

    def refresh_all(self) -> list[StageEntry]:
        for e in list(self._entries.values()):
            self.refresh_hash(e.stage_id)
        return self.list_entries()

    def is_live_eligible(self, stage_id: str) -> bool:
        """Future live-eligibility predicate; v0.1 never places real orders."""
        try:
            e = self.get(stage_id)
        except KeyError:
            return False
        if e.status == "validated":
            v = e.validation or {}
            return v.get("stage_hash") == e.stage_hash and v.get("pool_hash") == self.pool_hash
        if e.status == "manual_approved":
            m = e.manual_approval or {}
            return m.get("stage_hash") == e.stage_hash and m.get("pool_hash") == self.pool_hash
        return False
