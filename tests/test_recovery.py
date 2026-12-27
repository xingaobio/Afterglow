"""Whole-pipeline scenarios on a real State: second runs, recovery after a failure, undo followed by a run."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from afterglow import cli, pipeline
from afterglow.config import Backup, Config, Gpu, Grade, Immich, Organize, Paths, People, Process
from afterglow.context import Context
from afterglow.run_lock import RunLockedError, run_lock
from afterglow.state import State
from afterglow.util import exif
from tests.conftest import exif_with_time, make_sharp, tree_hashes


@pytest.fixture(autouse=True)
def exif_from_pillow(monkeypatch: pytest.MonkeyPatch) -> None:
    def read_batch(paths: list[Path], exiftool: str = "exiftool") -> dict[str, dict]:
        out = {}
        for p in paths:
            try:
                with Image.open(p) as im:
                    stamp = im.getexif().get_ifd(0x8769).get(0x9003)
            except OSError:
                continue
            out[str(p)] = exif.map_tags({"EXIF:DateTimeOriginal": stamp})
        return out

    monkeypatch.setattr(exif, "read_batch", read_batch)


class Lumen:
    """Every export differs from the one before, like a changed look would."""

    def __init__(self) -> None:
        self.exports = 0

    def analyze(self, paths: list[str]) -> dict:
        raise RuntimeError("no LUMEN here")

    def open(self, path: str) -> None: ...

    def auto_tone(self, path: str) -> None: ...

    def export(self, path: str, out: str, quality: int, long_edge: int | None) -> None:
        self.exports += 1
        with Image.open(path) as im:
            im.save(out, quality=50 + 5 * self.exports)

    def close(self) -> None: ...


class LLM:
    up = True
    caption = "湖边"

    def healthy(self) -> bool:
        return self.up

    def describe(self, data: bytes, language: str = "zh") -> dict:
        return {"caption": self.caption, "scene": "landscape", "tags": ["湖"], "style": "default"}

    def name_event(self, *args: Any) -> str:
        return "徒步"


class ImmichServer:
    def __init__(self) -> None:
        self.albums: dict[str, set[str]] = {}
        self.created = 0

    def libraries(self) -> list[dict]:
        return []

    def create_external_library(self, *args: Any, **kwargs: Any) -> str:
        return "lib"

    def scan_library(self, library_id: str) -> None: ...

    def wait_idle(self, timeout: float = 0) -> bool:
        return True

    def asset_by_path(self, path: str) -> dict | None:
        return {"id": path} if os.path.exists(path) else None

    def create_album(self, name: str, ids: list[str]) -> str:
        self.created += 1
        self.albums[f"{name}#{self.created}"] = set(ids)
        return f"{name}#{self.created}"

    def add_to_album(self, album_id: str, ids: list[str]) -> None:
        self.albums[album_id] |= set(ids)

    def delete_album(self, album_id: str) -> None:
        del self.albums[album_id]

    def update_asset(self, asset_id: str, **kwargs: Any) -> dict:
        return {}

    def upsert_tag(self, name: str) -> str:
        return name

    def tag_assets(self, *args: Any) -> None: ...

    def untag_assets(self, *args: Any) -> None: ...

    def people(self) -> list[dict]:
        return [{"id": "p1", "name": "Ann"}]

    def person_assets(self, person_id: str) -> list[dict]:
        root = self.library
        return [{"id": str(p), "originalPath": str(p)} for p in root.rglob("p*.jpg") if "_edit" not in p.name]

    def pause_job(self, job: str) -> None: ...

    def resume_job(self, job: str) -> None: ...


def make_config(tmp: Path, n: int = 3, mode: str = "copy_picks", **sections: Any) -> Config:
    (tmp / "src" / "a").mkdir(parents=True)
    for i in range(n):
        stamp = datetime(2024, 5, 12, 13) + timedelta(minutes=10 * i)
        make_sharp(i + 1).save(tmp / "src" / "a" / f"p{i}.jpg", exif=exif_with_time(f"{stamp:%Y:%m:%d %H:%M:%S}"))
    return Config(
        paths=Paths(source=tmp / "src", work=tmp / "work", output=tmp / "work" / "out", organized=tmp / "lib"),
        organize=Organize(mode=mode), gpu=Gpu(lock_file=tmp / "work" / "gpu.lock"), grade=Grade(mode="auto"),
        process=Process(scope="all"), **sections,
    )


def make_ctx(cfg: Config, dry_run: bool = False, immich: ImmichServer | None = None) -> Context:
    ctx = Context(config=cfg, state=State(cfg.paths.db), dry_run=dry_run)
    ctx._cache.update(lumen=Lumen(), lumen_lib=None, llm=LLM(), immich=immich)
    return ctx


def steps(ctx: Context, stage: str) -> dict[str, int]:
    return {k: v for k, v in ctx.state.stats()["steps"].get(stage, {}).items() if v}


def placed(cfg: Config, pattern: str = "*") -> list[Path]:
    return sorted(p for p in cfg.paths.organized.rglob(pattern) if not p.is_dir())


def everything(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


# --------------------------------------------------------------------------- dry run
@pytest.mark.parametrize("already_run", [False, True])
def test_dry_run_writes_nothing(tmp_path: Path, already_run: bool) -> None:
    cfg = make_config(tmp_path)
    ctx = make_ctx(cfg)
    if already_run:
        pipeline.run(ctx, ["index", "cull"])
    before, db = everything(tmp_path), list(ctx.state._conn.iterdump())
    ctx.dry_run = True
    report = pipeline.run(ctx)
    assert report.planned["index"] == (0 if already_run else 3)
    assert report.planned["cull"] == (0 if already_run else 3)
    assert report.planned["process"] == 3
    assert everything(tmp_path) == before and list(ctx.state._conn.iterdump()) == db
    assert ctx.lumen.exports == 0


def test_cli_dry_run_leaves_no_trace(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_config(tmp_path)
    file = tmp_path / "afterglow.toml"
    file.write_text(f'[paths]\nsource = "{tmp_path}/src"\nwork = "{tmp_path}/work"\norganized = "{tmp_path}/lib"\n'
                    f'output = "{tmp_path}/out"\n', encoding="utf-8")
    before = everything(tmp_path)
    assert cli.main(["--config", str(file), "run", "--dry-run"]) == 0
    assert everything(tmp_path) == before
    assert "index: 最多处理 3 个文件" in capsys.readouterr().out


# --------------------------------------------------------------------------- --only
def test_only_works_on_the_very_first_run(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    ctx = make_ctx(cfg)
    report = pipeline.run(ctx, ["index", "cull"], only_paths=[str(tmp_path / "src/a/p1.jpg")])
    assert steps(ctx, "index") == {"done": 1, "pending": 2} and steps(ctx, "cull") == {"done": 1, "pending": 2}
    assert not report.unmatched
    # a sibling whose name merely starts the same is not selected
    (tmp_path / "src/ab").mkdir()
    make_sharp(9).save(tmp_path / "src/ab/x.jpg")
    pipeline.run(ctx, ["index"], only_paths=[str(tmp_path / "src/a")])
    assert steps(ctx, "index") == {"done": 3, "pending": 1}


def test_only_without_a_match_is_reported(tmp_path: Path) -> None:
    ctx = make_ctx(make_config(tmp_path))
    report = pipeline.run(ctx, ["index"], only_paths=[str(tmp_path / "elsewhere")])
    assert report.unmatched and cli._run_exit(report) == cli.EXIT_FAILED


# --------------------------------------------------------------------------- failures
def test_failed_steps_are_retried_by_the_next_run(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    ctx = make_ctx(cfg)
    ctx.llm.up = False
    pipeline.run(ctx)
    assert steps(ctx, "understand") == {"failed": 3} and placed(cfg, "p*.jpg") == []
    ctx.llm.up = True
    pipeline.run(ctx)
    assert steps(ctx, "understand") == {"done": 3} and len(placed(cfg, "p?.jpg")) == 3


def test_unplugged_drive_stops_the_run_and_is_recovered(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    ctx = make_ctx(cfg)
    pipeline.run(ctx, ["index", "cull", "group", "understand"])
    os.rename(tmp_path / "src/a", tmp_path / "unplugged")
    report = pipeline.run(ctx)
    assert report.aborted == ["index"] and "process" not in report.stages
    assert steps(ctx, "process") == {"pending": 3}
    os.rename(tmp_path / "unplugged", tmp_path / "src/a")
    pipeline.run(ctx)
    assert steps(ctx, "process") == {"done": 3} and steps(ctx, "publish") == {"done": 3}


def test_corrupt_photo_is_not_published(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    (tmp_path / "src/a/bad.jpg").write_bytes(b"\xff\xd8 not really a jpeg")
    ctx = make_ctx(cfg)
    pipeline.run(ctx)
    assert placed(cfg, "bad*") == [] and len(placed(cfg, "p?.jpg")) == 3
    assert steps(ctx, "index") == {"done": 3, "failed": 1} and steps(ctx, "publish") == {"done": 3, "skipped": 1}


def test_empty_source_is_not_a_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = make_config(tmp_path, n=0, backup=Backup())
    cfg = dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, backup=tmp_path / "bak"))
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    ctx = make_ctx(cfg)
    report = pipeline.run(ctx, ["backup"])
    assert report.failed == 1 and ctx.state.get("last_backup_ok") is None


# --------------------------------------------------------------------------- undo
def test_undo_survives_the_next_run_until_redo(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    ctx = make_ctx(cfg)
    pipeline.run(ctx)
    count = len(placed(cfg))
    report = ctx.undo.undo(last=True)
    assert report.errors == [] and len(report.held) == 3 and placed(cfg) == []
    # new photos are still organized; the undone ones stay away
    make_sharp(8).save(tmp_path / "src/a/new.jpg", exif=exif_with_time("2024:05:12 15:00:00"))
    pipeline.run(ctx)
    assert {p.name for p in placed(cfg)} == {"new.jpg", "new_edit.jpg"}
    pipeline.run(ctx, ["publish"], redo="publish")
    assert len(placed(cfg)) == count + 2


def test_redo_only_releases_the_given_paths(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    ctx = make_ctx(cfg)
    pipeline.run(ctx)
    ctx.undo.undo(last=True)
    pipeline.run(ctx, ["publish"], redo="publish", only_paths=[str(tmp_path / "src/a/p1.jpg")])
    assert {p.name for p in placed(cfg)} == {"p1.jpg", "p1_edit.jpg"}


def test_undo_restores_the_overwritten_xmp(tmp_path: Path) -> None:
    cfg = make_config(tmp_path, n=1)
    ctx = make_ctx(cfg)
    pipeline.run(ctx)
    xmp = cfg.paths.output / "xmp/a/p0.xmp"
    first = xmp.read_text(encoding="utf-8")
    ctx.state.set_description(1, caption="改过的说明")
    pipeline.run(ctx, ["publish"])
    assert xmp.read_text(encoding="utf-8") != first
    assert ctx.undo.undo(last=True).errors == []
    assert xmp.read_text(encoding="utf-8") == first
    pipeline.run(ctx)
    assert xmp.read_text(encoding="utf-8") == first


def test_undo_all_removes_an_xmp_written_twice(tmp_path: Path) -> None:
    cfg = make_config(tmp_path, n=1)
    ctx = make_ctx(cfg)
    pipeline.run(ctx)
    ctx.state.set_description(1, caption="改过的说明")
    pipeline.run(ctx, ["publish"])
    assert ctx.undo.undo().errors == []
    assert placed(cfg) == [] and not (cfg.paths.output / "xmp/a/p0.xmp").exists()


def test_undone_albums_stay_away_and_come_back_with_redo(tmp_path: Path) -> None:
    cfg = make_config(tmp_path, immich=Immich(api_key="k"), people=People(min_photos=1))
    server = ImmichServer()
    server.library = cfg.paths.organized
    ctx = make_ctx(cfg, immich=server)
    pipeline.run(ctx)
    names = {a.split("#")[0] for a in server.albums}
    assert len(names) == 2  # the event and the person
    assert ctx.undo.undo(last=True).errors == [] and server.albums == {}
    pipeline.run(ctx)
    assert server.albums == {}
    pipeline.run(ctx, ["publish", "people"], redo="publish")
    assert {a.split("#")[0] for a in server.albums} == names and all(len(v) == 3 for v in server.albums.values())


def test_undone_move_is_not_moved_again(tmp_path: Path) -> None:
    cfg = make_config(tmp_path, mode="move")
    ctx = make_ctx(cfg)
    ctx.state.set("last_backup_ok", "2099-01-01T00:00:00Z")
    before = tree_hashes(cfg.paths.source)
    pipeline.run(ctx)
    assert tree_hashes(cfg.paths.source) == {}
    assert ctx.undo.undo(last=True).errors == []
    pipeline.run(ctx)
    assert tree_hashes(cfg.paths.source) == before
    assert len(ctx.state.files_where()) == 3 and ctx.state.files_where(missing=True) == []


# --------------------------------------------------------------------------- redo
def test_a_new_look_replaces_the_published_edit(tmp_path: Path) -> None:
    cfg = make_config(tmp_path, n=1)
    ctx = make_ctx(cfg)
    pipeline.run(ctx)
    [edit] = placed(cfg, "*_edit.jpg")
    first = edit.read_bytes()
    later = ["process", "merge", "video", "publish"]
    pipeline.run(ctx, later, redo="process")
    second = edit.read_bytes()
    assert second != first and second == (cfg.paths.output / "exports/a/p0.jpg").read_bytes()
    assert steps(ctx, "publish") == {"done": 1}
    assert ctx.undo.undo(last=True).errors == []
    assert edit.read_bytes() == first
    pipeline.run(ctx)
    assert edit.read_bytes() == first  # still undone
    pipeline.run(ctx, ["publish"], redo="publish")
    assert edit.read_bytes() == second


def test_an_edit_changed_by_hand_is_never_overwritten(tmp_path: Path) -> None:
    cfg = make_config(tmp_path, n=1)
    ctx = make_ctx(cfg)
    pipeline.run(ctx)
    [edit] = placed(cfg, "*_edit.jpg")
    edit.write_bytes(b"retouched by hand")
    pipeline.run(ctx, ["process", "publish"], redo="process")
    assert edit.read_bytes() == b"retouched by hand" and steps(ctx, "publish") == {"failed": 1}


def test_cli_redo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    def fake_run(ctx: Context, **kwargs: Any) -> pipeline.RunReport:
        calls.append(kwargs)
        return pipeline.RunReport(run_id=1)

    monkeypatch.setattr(pipeline, "run", fake_run)
    monkeypatch.setattr(cli, "_finish_report", lambda *a, **k: None)
    make_config(tmp_path, n=1)
    file = tmp_path / "afterglow.toml"
    file.write_text(f'[paths]\nsource = "{tmp_path}/src"\nwork = "{tmp_path}/work"\n',
                    encoding="utf-8")
    assert cli.main(["--config", str(file), "redo", "--stage", "process", "--only", "x"]) == 0
    assert calls == [{"stages": ["process", "merge", "video", "publish", "people"], "only_paths": ["x"],
                      "redo": "process"}]


# --------------------------------------------------------------------------- configuration and locking
@pytest.mark.parametrize("name", ["work", "output", "organized", "backup"])
def test_folders_may_not_overlap_the_source(tmp_path: Path, name: str) -> None:
    cfg = make_config(tmp_path, n=0)
    assert cfg.validate() == []
    (tmp_path / "alias").symlink_to(tmp_path / "src")
    for bad in (tmp_path / "src", tmp_path / "src/inside", tmp_path / "alias/inside", tmp_path):
        broken = dataclasses.replace(cfg, paths=dataclasses.replace(cfg.paths, **{name: bad}))
        assert any(f"paths.{name}" in p for p in broken.validate()), bad


def test_second_process_is_turned_away(tmp_path: Path) -> None:
    cfg = make_config(tmp_path, n=1)
    code = ("import sys, pathlib; from afterglow.config import from_dict; from afterglow.run_lock import run_lock\n"
            f"with run_lock(from_dict({{'paths': {{'work': {str(cfg.paths.work)!r}}}}})):\n"
            " print('held', flush=True); sys.stdin.read()")
    with subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        assert proc.stdout is not None and proc.stdout.readline() == b"held\n"
        ctx = make_ctx(cfg)
        with pytest.raises(RunLockedError):
            pipeline.run(ctx)
        assert ctx.state.latest_run_id() is None
        proc.communicate(b"")
    with run_lock(cfg):
        pass
