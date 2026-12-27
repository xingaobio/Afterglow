"""Undo log: record reversible actions and replay them backwards (ARCHITECTURE.md §7)."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from afterglow.state import HELD_PERSON_KEY
from afterglow.util.fs import atomic_copy

if TYPE_CHECKING:
    from afterglow.context import Context


@dataclass
class UndoReport:
    undone: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)  # human-readable actions (dry run)
    held: set[int] = field(default_factory=set)  # files `publish` now leaves alone until `afterglow redo`


class UndoLog:
    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    def record(
        self,
        action: str,
        src: str | os.PathLike[str] | None = None,
        dst: str | os.PathLike[str] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> int:
        """Append an undo entry for the current run and return its id."""
        return self.ctx.state.log_undo(
            self.ctx.run_id, action, None if src is None else str(src), None if dst is None else str(dst), meta
        )

    def undo(self, run_id: int | None = None, last: bool = False, dry_run: bool = False) -> UndoReport:
        """Revert entries (newest first) of `run_id`, of the latest run with entries (`last`), or of all runs."""
        state = self.ctx.state
        if last and run_id is None:
            run_id = state.latest_run_id(with_undo=True)
            if run_id is None:
                return UndoReport()
        report = UndoReport()
        deleted_albums: set[str] = set()
        for entry in state.undo_entries(run_id):
            label = f"#{entry['id']} {entry['action']} {entry['src'] or ''} {entry['dst'] or ''}".strip()
            try:
                note = self._revert(entry, dry_run, deleted_albums)
            except Exception as exc:
                self.ctx.log.exception("undo entry %s failed", entry["id"])
                report.errors.append(f"{label}: {type(exc).__name__}: {exc}")
                continue
            if dry_run:
                report.planned.append(label)
                continue
            self._forget(entry, report.held)
            state.mark_undone([entry["id"]])
            if note == "noop":
                report.skipped += 1
            else:
                report.undone += 1
        return report

    # ------------------------------------------------------------------ catalog follow-up
    def _forget(self, entry: dict[str, Any], held: set[int]) -> None:
        """Bring the catalog in line with a reverted entry and hold its files, so the next run does not redo it."""
        state, meta = self.ctx.state, entry["meta"] or {}
        for key in meta.get("keys", []):
            state.unset(key)
        if meta.get("person"):
            state.set(f"{HELD_PERSON_KEY}{meta['person']}", "1")
        ids = {int(i) for i in meta.get("files", [])}
        if entry["dst"] and entry["action"] in ("move", "symlink", "hardlink", "copy", "write_file"):
            ids |= self._files_of(entry)
        for file_id in ids - held:
            state.hold_file(file_id)
            state.set_step(file_id, "publish", "skipped", "已撤销，保持不动")
        held |= ids

    def _files_of(self, entry: dict[str, Any]) -> set[int]:
        """Catalog files behind an organized file, an exported edit or an XMP sidecar."""
        from afterglow.stages.publish import EDIT_KEY, ORGANIZED_KEY, file_sig

        state, paths = self.ctx.state, self.ctx.config.paths
        dst = Path(entry["dst"])
        names = {str(dst)}  # SafeFS logs resolved paths, the catalog keeps the configured spelling
        for root in (paths.organized, paths.output):
            if dst.is_relative_to(root.resolve()):
                names.add(str(root / dst.relative_to(root.resolve())))
        ids: set[int] = set()
        for name in names:
            if file_id := state.get(ORGANIZED_KEY + name):
                ids.add(int(file_id))
            if edit := state.get(EDIT_KEY + name):
                placed = json.loads(edit)
                ids.add(int(placed["file"]))
                if dst.exists():  # the previous edit is back: remember it as ours, but out of date
                    state.set(EDIT_KEY + name, json.dumps({**placed, "src": "", "dst": file_sig(dst)}))
                else:
                    state.unset(EDIT_KEY + name)
            ids.update(o["file_id"] for o in state.outputs(kind="xmp", path=name) if o["file_id"])
            rec = state.file_by_path(name) if entry["action"] == "move" else None
            if rec is not None:
                src = Path(entry["src"])
                root = paths.source.resolve()
                if src.is_relative_to(root):
                    src = paths.source / src.relative_to(root)
                    state.relocate_file(rec.id, str(src), str(src.relative_to(paths.source)))
                    ids.add(rec.id)
        return ids

    # ------------------------------------------------------------------ per-action handlers
    def _revert(self, entry: dict[str, Any], dry_run: bool, deleted_albums: set[str]) -> str:
        action = entry["action"]
        src, dst, meta = entry["src"], entry["dst"], entry["meta"] or {}
        if action == "move":
            return self._undo_move(src, dst, dry_run)
        if meta.get("overwrote"):
            return self._undo_overwrite(dst, meta.get("backup"), dry_run)
        if action in ("symlink", "hardlink", "copy", "write_file"):
            return self._undo_remove(dst, dry_run)
        if action == "mkdir":
            return self._undo_mkdir(dst, dry_run)
        if action.startswith("immich_"):
            return self._undo_immich(action, meta, dry_run, deleted_albums)
        raise ValueError(f"未知的撤销动作: {action}")

    @staticmethod
    def _undo_move(src: str, dst: str, dry_run: bool) -> str:
        if not os.path.lexists(dst):
            return "noop"
        if os.path.lexists(src):
            raise FileExistsError(f"原位置已被占用，无法移回: {src}")
        if not dry_run:
            Path(src).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(dst, src)
        return "ok"

    @staticmethod
    def _undo_remove(dst: str, dry_run: bool) -> str:
        if not os.path.lexists(dst):
            return "noop"
        if os.path.isdir(dst) and not os.path.islink(dst):
            raise IsADirectoryError(f"目标是目录，拒绝删除: {dst}")
        if not dry_run:
            os.unlink(dst)
        return "ok"

    @staticmethod
    def _undo_overwrite(dst: str, backup: str | None, dry_run: bool) -> str:
        if not os.path.lexists(dst):
            return "noop"
        if not backup or not os.path.exists(backup):
            raise FileNotFoundError(f"找不到覆盖前的版本，保留现有文件: {dst}")
        if not dry_run:
            atomic_copy(backup, dst)
            os.unlink(backup)
        return "ok"

    @staticmethod
    def _undo_mkdir(dst: str, dry_run: bool) -> str:
        if not os.path.isdir(dst):
            return "noop"
        if os.listdir(dst):
            return "noop"  # not empty: leave it, but the entry counts as handled
        if not dry_run:
            os.rmdir(dst)
        return "ok"

    def _undo_immich(self, action: str, meta: dict[str, Any], dry_run: bool, deleted_albums: set[str]) -> str:
        immich = self.ctx.immich
        if immich is None:
            raise RuntimeError("Immich 未启用，无法撤销 Immich 操作")
        if action == "immich_album":
            album_id = str(meta["album_id"])
            if not dry_run:
                immich.delete_album(album_id)
                deleted_albums.add(album_id)
            return "ok"
        if action == "immich_add_assets":
            return "noop"  # removing the album (a later-logged-first entry) drops its membership
        if action == "immich_tag":
            if not dry_run:
                immich.untag_assets(meta["tag_id"], list(meta.get("asset_ids", [])))
            return "ok"
        if action == "immich_description":
            if not dry_run:
                immich.update_asset(meta["asset_id"], description=meta.get("previous") or "")
            return "ok"
        raise ValueError(f"未知的撤销动作: {action}")
