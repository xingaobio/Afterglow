"""Monitoring page: collected data, run states, plan file, escaping and the local server."""

from __future__ import annotations

import http.client
import json
import os
import threading
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from afterglow import dashboard
from afterglow.config import Config, Paths
from afterglow.state import State, now_iso


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(paths=Paths(source=tmp_path / "source", work=tmp_path / "work", output=tmp_path / "output",
                              organized=tmp_path / "library"))


def page(config: Config, plan: Path | None = None) -> str:
    return dashboard.build_html(dashboard.collect(config, plan), config)


def add(state: State, name: str) -> int:
    return state.upsert_file({"path": f"/src/{name}", "rel_path": name, "kind": "raw", "ext": "arw"})


def test_empty_page_does_not_create_database(config: Config) -> None:
    html = page(config)
    assert "流水线还没有运行过" in html
    assert not config.paths.db.exists()


def test_stage_counts_failures_and_escaping(config: Config) -> None:
    state = State(config.paths.db)
    a, b, c = (add(state, n) for n in ("a.arw", "b.arw", "<c>.arw"))
    run = state.start_run(["index", "cull"])
    state.set_step(a, "index", "done")
    state.set_step(b, "index", "failed", "<script>x</script>")
    state.set_step(c, "index", "failed", "<script>x</script>")
    state.set_analysis(a, pick=0, reject_reason="blurry")
    state.finish_run(run, 1, 2, 0)
    [group] = state.failure_groups()
    assert group.pop("since")
    assert group == {"stage": "index", "error": "<script>x</script>", "count": 2, "example": "/src/<c>.arw"}
    state.close()

    html = page(config)
    assert "最近一次 #1：有失败" in html
    assert "建索引有 2 个文件失败" in html and "afterglow retry --stage index" in html
    assert "淘汰原因：模糊 1" in html
    assert "<script>x" not in html and "&lt;script&gt;x" in html and "/src/&lt;c&gt;.arw" in html


@pytest.mark.parametrize(("alive", "label"), [(True, "正在运行 #1：选片"), (False, "运行 #1 异常退出")])
def test_unfinished_run(config: Config, monkeypatch: pytest.MonkeyPatch, alive: bool, label: str) -> None:
    pids: list[int] = []
    monkeypatch.setattr(dashboard, "_is_alive", lambda pid: pids.append(pid) or alive)
    state = State(config.paths.db)
    run = state.start_run(["cull"])
    state.set_run_progress(run, "cull")
    assert label in page(config)
    assert set(pids) == {os.getpid()}
    state.finish_run(run, 0, 0, 0)
    assert state.recent_runs()[0]["progress"] is None
    state.close()
    assert "最近一次 #1：处理 0 个文件" in page(config)


def test_running_run_leads_even_when_a_newer_one_finished(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dashboard, "_is_alive", lambda pid: True)
    state = State(config.paths.db)
    older = state.start_run(["process"])
    state.set_run_progress(older, "process")
    state.finish_run(state.start_run(["index"]), 1, 0, 0)
    state.close()
    assert "正在运行 #1：调色导出" in page(config)


def test_run_without_files_and_empty_backup_are_flagged(config: Config, tmp_path: Path) -> None:
    config = replace(config, paths=replace(config.paths, backup=tmp_path / "backup"))
    state = State(config.paths.db)
    state.finish_run(state.start_run(["index"]), 0, 0, 0)
    state.set("last_backup_ok", now_iso())
    state.set("last_backup_files", "0")
    html = page(config)
    assert "没有处理任何文件" in html and "这次备份不能算数" in html
    state.set("last_backup_files", "1200")
    add(state, "a.arw")
    state.close()
    assert "，1,200 个文件" in page(config)


def test_dead_pid_is_not_alive() -> None:
    assert not dashboard._is_alive(2**22 + 1)  # above the kernel's largest pid


def test_dedup_reports(config: Config) -> None:
    folder = config.paths.reports / "dedup"
    folder.mkdir(parents=True)
    report = {
        "root": "/test", "raw_count": 3, "reclaimable_bytes": 2048, "problems": [{"path": "x", "error": "e"}],
        "groups": [{"copies": [{"verdict": "keep"}, {"verdict": "redundant"}, {"verdict": "keep_edits"}]}],
    }
    (folder / "dedup-1.json").write_text(json.dumps(report))
    (folder / "dedup-1.html").write_text("x")
    (folder / "dedup-2.json").write_text("{broken")
    [row] = dashboard.collect(config)["dedup"]
    assert (row["redundant"], row["keep_edits"], row["link"]) == (1, 1, "dedup/dedup-1.html")
    html = page(config)
    assert "2.0 KB" in html and 'href="dedup/dedup-1.html"' in html and "1 个文件需要检查" in html


def test_plan(config: Config, tmp_path: Path) -> None:
    plan = tmp_path / "plan.toml"
    plan.write_text('[[item]]\ntitle="甲"\nstatus="todo"\nlink="javascript:x"\n[[item]]\ntitle="乙"\nstatus="doing"\n')
    html = page(config, plan)
    assert html.index("进行中（1）") < html.index("待办（1）")
    assert "javascript:" not in html
    plan.write_text('[[item]]\ntitle="甲"\nstatus="later"\n')
    assert "plan.toml 读不出来" in page(config, plan)
    assert dashboard.load_plan(dashboard.PLAN_FILE)  # the committed plan is valid


@pytest.fixture
def port(config: Config) -> Iterator[int]:
    config.paths.reports.mkdir(parents=True)
    (config.paths.reports / "run-1-x.html").write_text("report")
    (config.paths.reports / "secret.txt").write_text("no")
    (config.paths.work / "outside.html").write_text("no")
    with dashboard.make_server(config, 0) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        yield server.server_port
        server.shutdown()
        thread.join()


@pytest.mark.parametrize(("path", "host", "status"), [
    ("/", "127.0.0.1:1", 200), ("/run-1-x.html", "localhost", 200), ("/", "evil.example", 403),
    ("/secret.txt", "localhost", 404), ("/../outside.html", "localhost", 404),
    ("/%2e%2e/outside.html", "localhost", 404), ("/missing.html", "localhost", 404),
])
def test_server(port: int, path: str, host: str, status: int) -> None:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", path, headers={"Host": host})
    response = conn.getresponse()
    body = response.read().decode()
    conn.close()
    assert response.status == status
    if path == "/" and status == 200:
        assert "自动刷新" in body
