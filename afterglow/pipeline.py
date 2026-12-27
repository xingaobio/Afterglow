"""Stage registry and scheduler (ARCHITECTURE.md §4)."""

from __future__ import annotations

import contextlib
import importlib
import inspect
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from afterglow.gpu_lock import GpuLock
from afterglow.run_lock import run_lock
from afterglow.stages.base import STAGE_ORDER, FileRecord, Stage, StepOutcome, order_stages

if TYPE_CHECKING:
    from afterglow.context import Context

log = logging.getLogger(__name__)

REGISTRY: dict[str, type[Stage]] = {}
MAX_CONSECUTIVE_ERRORS = 20


@dataclass
class StageReport:
    name: str
    ok: int = 0
    failed: int = 0
    skipped: int = 0
    aborted: bool = False
    error: str | None = None

    def count(self, outcomes: list[StepOutcome]) -> None:
        for o in outcomes:
            if o.status == "done":
                self.ok += 1
            elif o.status == "failed":
                self.failed += 1
            else:
                self.skipped += 1


@dataclass
class RunReport:
    run_id: int
    stages: dict[str, StageReport] = field(default_factory=dict)
    note: str = ""
    planned: dict[str, int] = field(default_factory=dict)  # dry run: files each stage would look at
    unmatched: bool = False  # --only selected no file at all

    @property
    def aborted(self) -> list[str]:
        return [name for name, s in self.stages.items() if s.aborted]

    @property
    def ok(self) -> int:
        return sum(s.ok for s in self.stages.values())

    @property
    def failed(self) -> int:
        return sum(s.failed for s in self.stages.values())

    @property
    def skipped(self) -> int:
        return sum(s.skipped for s in self.stages.values())


def load_stages() -> dict[str, type[Stage]]:
    """Import afterglow.stages.<name> for every canonical stage and register its Stage subclass.

    A module that fails to import is logged and skipped; names already registered are kept.
    """
    for name in STAGE_ORDER:
        if name in REGISTRY:
            continue
        module_name = f"afterglow.stages.{name}"
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            log.warning("阶段模块 %s 无法导入，已跳过: %s", name, exc)
            continue
        found = [
            obj
            for _, obj in inspect.getmembers(module, inspect.isclass)
            if issubclass(obj, Stage) and obj is not Stage and not inspect.isabstract(obj)
            and getattr(obj, "name", None) == name
        ]
        if not found:
            log.warning("module %s defines no Stage named %r", module_name, name)
            continue
        REGISTRY[name] = found[0]
    return REGISTRY


def _scope_roots(only_paths: list[str] | None) -> list[str] | None:
    return None if only_paths is None else [str(Path(p).expanduser().absolute()) for p in only_paths]


def _normalise(batch: list[FileRecord], outcomes: list[StepOutcome]) -> list[StepOutcome]:
    """One outcome per batch file: last wins; files without an outcome fail."""
    by_id = {o.file_id: o for o in outcomes}
    result: list[StepOutcome] = []
    for rec in batch:
        result.append(by_id.pop(rec.id, None) or StepOutcome.failed(rec.id, "stage returned no outcome"))
    result.extend(by_id.values())
    return result


def _run_per_file(ctx: Context, stage: Stage, batch_size: int, rep: StageReport) -> None:
    errors_in_row = 0
    while True:
        batch = stage.select(ctx, batch_size)
        if not batch:
            return
        try:
            outcomes = stage.run(ctx, batch)
            errors_in_row = 0
        except Exception as exc:
            errors_in_row += 1
            log.exception("stage %s raised on a batch of %d files", stage.name, len(batch))
            outcomes = [StepOutcome.failed(rec.id, exc) for rec in batch]
            if errors_in_row >= MAX_CONSECUTIVE_ERRORS:
                rep.aborted = True
                rep.error = f"连续 {MAX_CONSECUTIVE_ERRORS} 次异常，阶段中止"
        outcomes = _normalise(batch, outcomes)
        rep.count(outcomes)
        ctx.state.set_steps(outcomes, stage.name)
        if rep.aborted:
            log.error("阶段 %s: %s", stage.name, rep.error)
            return


def _run_global(ctx: Context, stage: Stage, rep: StageReport) -> None:
    try:
        outcomes = stage.run(ctx, [])
    except Exception as exc:
        log.exception("global stage %s raised", stage.name)
        rep.failed += 1
        rep.error = f"{type(exc).__name__}: {exc}"
        return
    rep.count(outcomes)
    if outcomes:
        ctx.state.set_steps(outcomes, stage.name)


def run(
    ctx: Context,
    stages: list[str] | None = None,
    batch_size: int | None = None,
    only_paths: list[str] | None = None,
    redo: str | None = None,
) -> RunReport:
    """Run the requested stages (canonical order) and record everything in the `runs` table.

    Steps that failed earlier are tried again.  `redo` first resets that stage for the files in scope, finished
    or undone ones included.  Raises RunLockedError while another process runs.  A dry run only plans.
    """
    if ctx.dry_run:
        return _plan(ctx, stages, only_paths, redo)
    with run_lock(ctx.config):
        return _run(ctx, stages, batch_size, only_paths, redo)


def _reset_steps(ctx: Context, names: list[str], redo: str | None) -> None:
    if redo is not None:
        ctx.state.reset_stage(redo, only_failed=False)
        ctx.state.release_held()
    for name in names:
        ctx.state.reset_stage(name, only_failed=True)


def _plan(ctx: Context, stages: list[str] | None, only_paths: list[str] | None, redo: str | None) -> RunReport:
    """Dry run: discover files and count the work on an in-memory copy of the catalog; no stage is executed."""
    names = [n for n in order_stages(stages) if n in load_stages()]
    report = RunReport(run_id=0, note="dry-run")
    real = ctx.state
    ctx.state = real.snapshot()
    try:
        ctx.state.set_scope_paths(_scope_roots(only_paths))
        _reset_steps(ctx, names, redo)
        for name in names:
            rep = report.stages[name] = StageReport(name)
            discover = getattr(REGISTRY[name](), "discover", None)
            if callable(discover):
                try:
                    discover(ctx)
                except Exception as exc:
                    log.error("[dry-run] 阶段 %s: %s", name, exc)
                    rep.aborted, rep.error = True, str(exc)
                    break
            per_file = REGISTRY[name].per_file
            report.planned[name] = ctx.state.count_pending(name) if per_file else ctx.state.count_in_scope()
        report.unmatched = only_paths is not None and ctx.state.count_in_scope() == 0
    finally:
        ctx.state.close()
        ctx.state = real
    return report


def _run(
    ctx: Context, stages: list[str] | None, batch_size: int | None, only_paths: list[str] | None, redo: str | None
) -> RunReport:
    names = order_stages(stages)
    load_stages()
    available = [n for n in names if n in REGISTRY]
    for n in names:
        if n not in REGISTRY:
            log.warning("阶段 %s 未注册，已跳过", n)
    size = batch_size or ctx.config.run.batch_size
    run_id = ctx.state.start_run(available)
    ctx.run_id = run_id
    report = RunReport(run_id=run_id)
    ctx.state.set_requires_map({n: tuple(REGISTRY[n].requires) for n in REGISTRY})
    ctx.state.set_scope_paths(_scope_roots(only_paths))
    _reset_steps(ctx, available, redo)
    try:
        for name in available:
            cls = REGISTRY[name]
            stage = cls()
            rep = report.stages[name] = StageReport(name)
            log.info("开始阶段: %s", name)
            ctx.state.set_run_progress(run_id, name)
            guard = GpuLock(ctx) if cls.uses_gpu else contextlib.nullcontext()
            try:
                with guard:
                    if cls.per_file:
                        _run_per_file(ctx, stage, size, rep)
                    else:
                        _run_global(ctx, stage, rep)
            except Exception as exc:
                log.exception("stage %s aborted", name)
                rep.aborted = True
                rep.error = f"{type(exc).__name__}: {exc}"
            log.info("阶段 %s 完成: 成功 %d，失败 %d，跳过 %d", name, rep.ok, rep.failed, rep.skipped)
            if name == "index" and rep.aborted:
                log.error("无法读取源目录，后面的阶段不再运行")
                break
        report.unmatched = only_paths is not None and ctx.state.count_in_scope() == 0
        if report.unmatched:
            log.error("--only 没有匹配到任何照片: %s", ", ".join(only_paths or []))
            report.note = "no files matched --only"
    except BaseException:
        report.note = (report.note + " interrupted").strip()
        raise
    finally:
        aborted = [n for n, r in report.stages.items() if r.aborted]
        if aborted:
            report.note = (report.note + " aborted: " + ",".join(aborted)).strip()
        ctx.state.set_scope_paths(None)
        # A global stage that raises leaves no failed step behind, so this note is its only record.
        for r in report.stages.values():
            if r.error and not r.aborted:
                report.note = f"{report.note} {r.name}: {r.error[:200]}".strip()
        ctx.state.finish_run(run_id, report.ok, report.failed, report.skipped, report.note)
    return report
