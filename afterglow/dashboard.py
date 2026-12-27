"""Local monitoring page: pipeline status, analysis records and the project plan (ARCHITECTURE.md §13).

`write` renders one self-contained file next to the run reports; `make_server` serves the same page live on
127.0.0.1.  Both only read the database, and neither creates one.
"""

from __future__ import annotations

import json
import logging
import tomllib
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from afterglow.config import Config
from afterglow.report import _GROUP_LABELS, _REJECT_LABELS, _disk_rows, _e, _fmt_bytes
from afterglow.stages.base import STAGE_ORDER, STAGES_WITHOUT_FILE_STEPS
from afterglow.state import State
from afterglow.util.fs import atomic_write_bytes

log = logging.getLogger(__name__)

PLAN_FILE = Path(__file__).resolve().parent.parent / "plan.toml"
BACKUP_MAX_AGE = timedelta(days=7)
REFRESH_SECONDS = 10

_STAGE_LABELS = {
    "backup": "备份", "index": "建索引", "cull": "选片", "group": "分组", "understand": "打标签", "process": "调色导出",
    "merge": "合成", "video": "视频", "publish": "发布", "people": "人物相册",
}
# step status -> (label, css class), in the order the bar is drawn
_STEP_LABELS = {"done": "完成", "skipped": "跳过", "failed": "失败", "pending": "待处理"}
_PLAN_LABELS = {"doing": "进行中", "todo": "待办", "blocked": "等待中", "done": "已完成"}

_CSS = """
:root{color-scheme:light;--page:#f9f9f9;--surface:#fff;--ink:#191919;--ink2:#666;--line:#e7e7e7;--track:#e7e7e7;
--done:#257de0;--skipped:#9c9c9c;--failed:#dc3c3d;--bad:#b92526;--warn:#fbb315;--good:#0aac23}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#0b0b0b;--surface:#191919;--ink:#efefef;
--ink2:#9c9c9c;--line:#303030;--track:#383838;--done:#338ced;--skipped:#7a7a7a;--bad:#f07c7d}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);line-height:1.6;
font-family:system-ui,-apple-system,"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif}
main{max-width:1080px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:1.5rem;margin:0;line-height:1.35}h2{font-size:1.1rem;margin:36px 0 10px}
h3{font-size:.95rem;margin:18px 0 6px}
p{margin:4px 0}.muted{color:var(--ink2);font-size:.9rem}a{color:inherit;text-underline-offset:3px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:12px 16px;overflow-x:auto}
.todo{list-style:none;margin:16px 0 0;padding:0}.todo li{padding:8px 0;border-top:1px solid var(--line)}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:8px;background:var(--skipped)}
.dot.bad{background:var(--failed)}.dot.warn{background:var(--warn)}.dot.good{background:var(--good)}
.dot.run{background:var(--done)}
.figs{display:flex;flex-wrap:wrap;gap:12px 40px}.figs b{display:block;font-size:1.5rem;font-weight:600;line-height:1.3}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{padding:7px 14px 7px 0;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
tr:last-child td{border-bottom:0}th{color:var(--ink2);font-weight:500;white-space:nowrap}
.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.nw{white-space:nowrap}
.n+:not(.n){padding-left:10px}td.bad{color:var(--bad);font-weight:600}
.bar{display:flex;gap:2px;height:8px;min-width:140px;margin-top:9px}.bar i{border-radius:4px;min-width:3px}
.bar .done,.key .done{background:var(--done)}.bar .skipped,.key .skipped{background:var(--skipped)}
.bar .failed,.key .failed{background:var(--failed)}.bar .pending,.key .pending{background:var(--track)}
.key span{margin-right:16px}.key i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
code{font-size:.88em;overflow-wrap:anywhere}.todo code{white-space:nowrap}h2+.card>h3:first-child{margin-top:4px}
@media (max-width:700px){.wide{min-width:760px}}
#offline{display:none;color:var(--bad)}
"""

# Replaces the page content in place, so scroll position survives; on failure the last content stays visible.
_LIVE_JS = """
setInterval(async()=>{const off=document.getElementById('offline');try{const r=await fetch('/',{cache:'no-store'});
if(!r.ok)throw 0;const d=new DOMParser().parseFromString(await r.text(),'text/html');
document.querySelector('main').innerHTML=d.querySelector('main').innerHTML}
catch{if(off)off.style.display='block'}},%d);
"""


# --------------------------------------------------------------------------- collecting
def _is_alive(pid: int) -> bool:
    """True while `pid` is still an Afterglow process (the number may have been reused since)."""
    try:
        return b"afterglow" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def _run_state(run: dict[str, Any]) -> tuple[str, str]:
    """(label, dot class) for one row of `runs`."""
    note = run["note"] or ""
    if not run["finished_at"]:
        progress = run["progress"]
        if not progress:
            return "未结束", "warn"
        return ("运行中", "run") if _is_alive(progress["pid"]) else ("异常退出", "bad")
    if "interrupted" in note:
        return "已中断", "warn"
    if "aborted" in note:
        return "阶段中止", "bad"
    if run["failed"]:
        return "有失败", "bad"
    if not run["ok"] and not run["skipped"] and "dry-run" not in note:
        return "处理 0 个文件", ""
    return ("模拟运行", "") if "dry-run" in note else ("完成", "good")


def load_plan(path: Path) -> list[dict[str, Any]]:
    """Items of plan.toml; raises ValueError when the file is malformed."""
    if not path.is_file():
        return []
    items = tomllib.loads(path.read_text(encoding="utf-8")).get("item", [])
    if not isinstance(items, list):
        raise ValueError("条目要写成 [[item]]")
    for n, item in enumerate(items, 1):
        if not isinstance(item, dict) or not item.get("title"):
            raise ValueError(f"第 {n} 项缺少 title")
        if item.get("status") not in _PLAN_LABELS:
            raise ValueError(f"“{item['title']}”的 status 应为 {' | '.join(_PLAN_LABELS)}")
    return items


def _dedup_reports(folder: Path) -> list[dict[str, Any]]:
    """Summaries of the `afterglow dedup` JSON files below `folder`, newest first."""
    out: list[dict[str, Any]] = []
    for path in folder.glob("**/dedup-*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            copies = [c for g in data["groups"] for c in g["copies"]]
            out.append({
                "time": datetime.fromtimestamp(path.stat().st_mtime, UTC),
                "root": data["root"], "raw_count": data["raw_count"], "groups": len(data["groups"]),
                "redundant": sum(c["verdict"] == "redundant" for c in copies),
                "keep_edits": sum(c["verdict"] == "keep_edits" for c in copies),
                "reclaimable_bytes": data["reclaimable_bytes"], "problems": len(data["problems"]),
                "link": path.with_suffix(".html").relative_to(folder).as_posix()
                if path.with_suffix(".html").is_file() else None,
            })
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("无法读取查重报告 %s: %s", path, exc)
    return sorted(out, key=lambda r: r["time"], reverse=True)


def collect(config: Config, plan_file: Path | None = None) -> dict[str, Any]:
    """Everything the page shows.  `library` is None until the first `afterglow setup` or `run`."""
    data: dict[str, Any] = {
        "now": datetime.now(UTC), "library": None, "runs": [], "failures": [], "rejects": {},
        "last_backup": None, "backup_files": None, "reports": {},
        "dedup": _dedup_reports(config.paths.reports), "plan": [], "plan_error": None,
    }
    try:
        data["plan"] = load_plan(plan_file or PLAN_FILE)
    except (OSError, ValueError) as exc:
        data["plan_error"] = str(exc)
    if config.paths.db.is_file():
        state = State(config.paths.db)
        try:
            data.update(library=state.stats(), runs=state.recent_runs(), failures=state.failure_groups(),
                        rejects=state.reject_counts(), last_backup=state.get("last_backup_ok"),
                        backup_files=state.get("last_backup_files"))
        finally:
            state.close()
    for run in data["runs"]:
        pages = sorted(config.paths.reports.glob(f"run-{run['id']}-*.html"))
        if pages:
            data["reports"][run["id"]] = pages[-1].name
    return data


# --------------------------------------------------------------------------- rendering
def _when(value: str | datetime | None) -> str:
    """Local time for people; the database keeps UTC."""
    if not value:
        return "-"
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def _duration(start: str, end: str | datetime) -> str:
    stop = datetime.fromisoformat(end) if isinstance(end, str) else end
    minutes = int((stop - datetime.fromisoformat(start)).total_seconds() // 60)
    if minutes < 1:
        return "不到 1 分钟"
    hours, rest = divmod(minutes, 60)
    return f"{hours} 小时 {rest} 分" if hours else f"{minutes} 分钟"


def _stage(name: str) -> str:
    return _STAGE_LABELS.get(name, name)


def _link(href: str, text: str) -> str:
    return f'<a href="{_e(quote(href))}">{_e(text)}</a>'


def _headline(data: dict[str, Any]) -> tuple[str, str]:
    runs = data["runs"]
    if not runs:
        return "流水线还没有运行过", "先运行 afterglow doctor 检查环境，再用 afterglow run --dry-run 试跑。"
    run = next((r for r in runs if _run_state(r)[0] == "运行中"), runs[0])  # runs can overlap
    label, _ = _run_state(run)
    counts = f"成功 {run['ok']:,}，失败 {run['failed']:,}，跳过 {run['skipped']:,}。"
    if label == "运行中":
        p = run["progress"]
        return (f"正在运行 #{run['id']}：{_stage(p['stage'])}",
                f"{_when(run['started_at'])} 开始，已运行 {_duration(run['started_at'], data['now'])}；"
                f"当前阶段始于 {_when(p['since'])}。")
    if not run["finished_at"]:
        return f"运行 #{run['id']} {label}", f"{_when(run['started_at'])} 开始，没有正常结束的记录。"
    return (f"当前没有运行，最近一次 #{run['id']}：{label}",
            f"{_when(run['finished_at'])} 结束，用时 {_duration(run['started_at'], run['finished_at'])}。{counts}")


def _attention(data: dict[str, Any], config: Config) -> list[tuple[str, str]]:
    """(dot class, html) for everything that needs a person."""
    out: list[tuple[str, str]] = []
    if data["runs"]:
        run = data["runs"][0]
        label, cls = _run_state(run)
        if label in ("异常退出", "阶段中止", "已中断", "未结束"):
            where = f"，停在“{_e(_stage(run['progress']['stage']))}”" if run["progress"] else ""
            out.append((cls, f"运行 #{run['id']} {label}{where}。请查看日志 <code>{_e(config.paths.logs)}</code>；"
                             "再次执行 <code>afterglow run</code> 会从未完成的文件继续。"))
        if label == "处理 0 个文件" and (not data["library"]["files_total"]
                                   or any(c["pending"] for c in data["library"]["steps"].values())):
            out.append(("warn", f"运行 #{run['id']} 正常结束，但没有处理任何文件，而图库为空或仍有待处理的文件。"
                                "请检查源盘是否已挂载，以及 <code>--only</code> 的路径。"))
    if data["library"]:
        for stage, counts in data["library"]["steps"].items():
            if counts["failed"]:
                since = min((f["since"] for f in data["failures"] if f["stage"] == stage), default=None)
                out.append(("bad", f"{_e(_stage(stage))}有 {counts['failed']:,} 个文件失败，最早的在 {_when(since)}。"
                                   "失败的文件不会自动重试，处理原因后执行 "
                                   f"<code>afterglow retry --stage {_e(stage)}</code>。"))
        if config.paths.backup is None:
            out.append(("warn", "没有设置备份盘（<code>paths.backup</code>），备份阶段会跳过。"))
        elif not data["last_backup"]:
            out.append(("warn", "还没有通过校验的备份。"))
        elif data["backup_files"] == "0":
            out.append(("bad", "最近一次备份里没有任何文件，源盘可能没有挂载。这次备份不能算数。"))
        elif data["now"] - datetime.fromisoformat(data["last_backup"]) > BACKUP_MAX_AGE:
            out.append(("warn", f"上次通过校验的备份是 {_when(data['last_backup'])}，"
                                f"已超过 {BACKUP_MAX_AGE.days} 天。"))
    if data["dedup"] and data["dedup"][0]["problems"]:
        out.append(("warn", f"最近一次查重有 {data['dedup'][0]['problems']} 个文件需要检查。"))
    if data["plan_error"]:
        out.append(("warn", f"plan.toml 读不出来：{_e(data['plan_error'])}"))
    return out


def _stages_html(data: dict[str, Any]) -> str:
    out = ['<p class="muted key">', *(f'<span><i class="{k}"></i>{v}</span>' for k, v in _STEP_LABELS.items()),
           '</p><table class="wide"><tr><th>阶段</th><th style="width:40%">进度</th>',
           *(f'<th class="n">{v}</th>' for v in _STEP_LABELS.values()), "</tr>"]
    for stage in STAGE_ORDER:
        name = f'<td class="nw">{_stage(stage)} <span class="muted">{stage}</span></td>'
        if stage in STAGES_WITHOUT_FILE_STEPS:
            text = "按整个图库运行，不逐个文件计数"
            if stage == "backup":
                text = f"上次通过校验：{_when(data['last_backup'])}"
                if data["backup_files"]:
                    text += f"，{int(data['backup_files']):,} 个文件"
            out.append(f'<tr>{name}<td colspan="5" class="muted">{text}</td></tr>')
            continue
        counts = data["library"]["steps"][stage]
        bar = "".join(f'<i class="{k}" style="flex:{counts[k]}" title="{v} {counts[k]:,}"></i>'
                      for k, v in _STEP_LABELS.items() if counts[k])
        cells = "".join(f'<td class="n{" bad" if k == "failed" and counts[k] else ""}">{counts[k]:,}</td>'
                        for k in _STEP_LABELS)
        out.append(f'<tr>{name}<td><div class="bar">{bar}</div></td>{cells}</tr>')
    out.append("</table>")
    return "".join(out)


def _runs_html(data: dict[str, Any]) -> str:
    out = ['<table class="wide"><tr><th>运行</th><th>状态</th><th>开始</th><th>用时</th><th>阶段</th>'
           '<th class="n">成功</th><th class="n">失败</th><th class="n">跳过</th><th>报告</th></tr>']
    for run in data["runs"]:
        label, cls = _run_state(run)
        stages = [s for s in run["stages"].split(",") if s]
        names = "全部" if len(stages) == len(STAGE_ORDER) else "、".join(_stage(s) for s in stages)
        end = run["finished_at"] or (data["now"] if label == "运行中" else None)
        page = data["reports"].get(run["id"])
        note = f'<div class="muted">{_e(run["note"])}</div>' if run["note"] and run["note"] != "dry-run" else ""
        # The totals are only written when a run ends.
        totals = ([f"{run['ok']:,}", f"{run['failed']:,}", f"{run['skipped']:,}"] if run["finished_at"] else ["-"] * 3)
        out.append(
            f'<tr><td>#{run["id"]}</td><td class="nw"><span class="dot {cls}"></span>{label}</td>'
            f'<td class="nw">{_when(run["started_at"])}</td>'
            f'<td class="nw">{_duration(run["started_at"], end) if end else "-"}</td><td>{_e(names) or "-"}{note}</td>'
            f'<td class="n">{totals[0]}</td><td class="n{" bad" if run["failed"] else ""}">{totals[1]}</td>'
            f'<td class="n">{totals[2]}</td><td>{_link(page, "打开") if page else "-"}</td></tr>')
    out.append("</table>")
    return "".join(out)


def _failures_html(data: dict[str, Any]) -> str:
    out = ['<table class="wide"><tr><th>阶段</th><th>错误</th><th>示例文件</th><th>最早时间</th>'
           '<th class="n">文件数</th></tr>']
    for f in data["failures"]:
        out.append(f'<tr><td class="nw">{_e(_stage(f["stage"]))}</td><td>{_e(f["error"] or "没有错误信息")}</td>'
                   f'<td><code>{_e(f["example"])}</code></td><td class="nw">{_when(f["since"])}</td>'
                   f'<td class="n">{f["count"]:,}</td></tr>')
    out.append("</table>")
    return "".join(out)


def _counts_line(counts: dict[str, int], labels: dict[str, str]) -> str:
    rows = sorted(counts.items(), key=lambda kv: -kv[1])
    return "，".join(f"{_e(labels.get(k, k))} {n:,}" for k, n in rows)


def _dedup_html(data: dict[str, Any]) -> str:
    out = ['<table class="wide"><tr><th>时间</th><th>目录</th><th class="n">RAW</th><th class="n">重复组</th>'
           '<th class="n">可释放副本</th><th class="n">因修图保留</th><th class="n">可节省</th><th>报告</th></tr>']
    for r in data["dedup"][:20]:
        out.append(f'<tr><td class="nw">{_when(r["time"])}</td><td><code>{_e(r["root"])}</code></td>'
                   f'<td class="n">{r["raw_count"]:,}</td><td class="n">{r["groups"]:,}</td>'
                   f'<td class="n">{r["redundant"]:,}</td><td class="n">{r["keep_edits"]:,}</td>'
                   f'<td class="n">{_fmt_bytes(r["reclaimable_bytes"])}</td>'
                   f'<td>{_link(r["link"], "打开") if r["link"] else "-"}</td></tr>')
    out.append("</table>")
    return "".join(out)


def _plan_html(data: dict[str, Any]) -> str:
    out: list[str] = []
    for status, label in _PLAN_LABELS.items():
        items = [i for i in data["plan"] if i["status"] == status]
        if not items:
            continue
        out.append(f"<h3>{label}（{len(items)}）</h3><table>")
        for item in items:
            link = str(item.get("link", ""))
            title = _e(item["title"])
            if link.startswith("https://"):
                title = f'<a href="{_e(link)}">{title}</a>'
            if item.get("proposed"):
                title += ' <span class="muted">建议</span>'
            out.append(f'<tr><td style="width:38%">{title}</td><td class="muted">{_e(item.get("note", ""))}</td></tr>')
        out.append("</table>")
    return "".join(out)


def build_html(data: dict[str, Any], config: Config, live: bool = False) -> str:
    """Render the page: inline CSS, no external resources, every name and message escaped."""
    title, detail = _headline(data)
    out = [
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>Afterglow 监控</title><style>{_CSS}</style></head><body><main>",
        f'<h1>{_e(title)}</h1><p class="muted">{_e(detail)}</p>',
        '<p id="offline">监控服务已断开，下面是断开前的内容。</p>',
    ]
    attention = _attention(data, config)
    if attention:
        out.append('<ul class="todo">')
        out.extend(f'<li><span class="dot {cls}"></span>{text}</li>' for cls, text in attention)
        out.append("</ul>")

    lib = data["library"]
    out.append('<h2>流程状态</h2><div class="card">')
    if lib and lib["files_total"]:
        out.append(_stages_html(data))
    else:
        out.append('<p class="muted">图库里还没有文件。第一次运行后，这里显示每个阶段的进度。</p>')
    out.append("</div>")
    if data["runs"]:
        out.append(f'<h3>最近 {len(data["runs"])} 次运行</h3><div class="card">{_runs_html(data)}</div>')
    if data["failures"]:
        out.append(f'<h3>尚未解决的失败</h3><div class="card">{_failures_html(data)}</div>')

    out.append("<h2>分析记录</h2>")
    if lib and lib["files_total"]:
        out.append(f'<div class="card"><div class="figs"><div>文件<b>{lib["files_total"]:,}</b></div>'
                   f'<div>精选<b>{lib["picks"]:,}</b></div><div>淘汰<b>{sum(data["rejects"].values()):,}</b></div>'
                   f'<div>事件<b>{lib["groups"].get("event", 0):,}</b></div></div>')
        if data["rejects"]:
            out.append(f'<p class="muted">淘汰原因：{_counts_line(data["rejects"], _REJECT_LABELS)}</p>')
        others = {k: n for k, n in lib["groups"].items() if k != "event"}
        if others:
            out.append(f'<p class="muted">识别出的分组：{_counts_line(others, _GROUP_LABELS | {"person": "人物"})}</p>')
        if lib["missing"]:
            out.append(f'<p class="muted">源盘上已找不到的文件：{lib["missing"]:,}</p>')
        out.append("</div>")
    out.append('<h3>RAW 查重</h3><div class="card">')
    out.append(_dedup_html(data) if data["dedup"] else
               f'<p class="muted">还没有查重报告。把报告写到 <code>{_e(config.paths.reports / "dedup")}</code> '
               "就会出现在这里。</p>")
    out.append("</div>")
    disks = _disk_rows(config)
    if disks:
        out.append('<h3>磁盘</h3><div class="card"><table class="wide">')
        out.extend(f'<tr><td class="nw">{_e(a)}</td><td><code>{_e(b)}</code></td><td>{_e(c)}</td></tr>'
                   for a, b, c in disks)
        out.append("</table></div>")

    out.append('<h2>项目计划</h2><div class="card">')
    out.append(_plan_html(data) or '<p class="muted">plan.toml 里还没有条目。</p>')
    out.append("</div>")
    refresh = f"，每 {REFRESH_SECONDS} 秒自动刷新" if live else "，每次运行结束后更新"
    out.append(f'<p class="muted" style="margin-top:24px">数据截至 {_when(data["now"])}{refresh}。</p></main>')
    if live:
        out.append(f"<script>{_LIVE_JS % (REFRESH_SECONDS * 1000)}</script>")
    out.append("</body></html>")
    return "".join(out)


def write(config: Config) -> Path:
    """Write reports/dashboard.html and return its path."""
    path = config.paths.reports / "dashboard.html"
    atomic_write_bytes(path, build_html(collect(config), config).encode())
    return path


# --------------------------------------------------------------------------- live page
def make_server(config: Config, port: int) -> ThreadingHTTPServer:
    """HTTP server on 127.0.0.1: `/` is the live page, other paths are HTML reports in `paths.reports`."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - name required by http.server
            # Another site may resolve its own name to 127.0.0.1; answer only to local names.
            if (self.headers.get("Host") or "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
                self.send_error(403)
                return
            name = unquote(urlsplit(self.path).path).lstrip("/")
            try:
                if not name:
                    body = build_html(collect(config), config, live=True).encode()
                else:
                    root = config.paths.reports.resolve()
                    path = (root / name).resolve()
                    if path.suffix != ".html" or not path.is_relative_to(root) or not path.is_file():
                        self.send_error(404)
                        return
                    body = path.read_bytes()
            except Exception:
                log.exception("监控页生成失败")
                self.send_error(500)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            log.debug(format, *args)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
