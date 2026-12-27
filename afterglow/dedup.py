"""Read-only duplicate RAW report (ARCHITECTURE.md §12).

Finds byte-identical RAW files, protects copies that carry their own edits, and estimates the space the
remaining copies take.  Nothing in the scanned folder is written, renamed or deleted; no database is used.
"""

from __future__ import annotations

import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from afterglow.config import RAW_EXTENSIONS, kind_of
from afterglow.report import _CSS, _e, _fmt_bytes
from afterglow.stages.index import SKIP_DIRS
from afterglow.util.fs import atomic_write_bytes, is_under
from afterglow.util.hashing import sha256_file

log = logging.getLogger(__name__)

SIDECAR_EXTENSIONS = {"xmp", "dtdata", "pp3", "dop"}
IMAGE_KINDS = {"jpeg", "heic", "png"}  # kind_of() maps TIFF and WebP to "png"
SEPARATORS = " ._-("
HEAD_BYTES = 64 * 1024

# darktable numbers duplicate edits <stem>_NN.<ext>.xmp with at least two digits.
_VERSION_RE = re.compile(r"^(?P<stem>.+)_(?P<number>\d{2}|[1-9]\d{2,})$")
# Bookkeeping that differs between two sidecars even when the edit itself is the same.
_VOLATILE_XMP = {
    "import_timestamp", "change_timestamp", "export_timestamp", "print_timestamp",
    "MetadataDate", "ModifyDate", "DerivedFrom",
}

KEEP, KEEP_EDITS, REDUNDANT = "keep", "keep_edits", "redundant"
_VERDICT_LABELS = {KEEP: "建议保留", KEEP_EDITS: "需保留（内容独有）", REDUNDANT: "可释放"}


class DedupError(ValueError):
    """The requested scan is not allowed or not possible."""


@dataclass(eq=False)
class RawCopy:
    """One RAW file plus the files that belong to it."""

    path: Path
    stat: os.stat_result
    sidecars: dict[str, list[Path]] = field(default_factory=lambda: defaultdict(list))  # edit version -> files
    others: list[Path] = field(default_factory=list)  # exports and any other file named after the RAW
    signature: frozenset[Hashable] = frozenset()
    verdict: str = KEEP
    reason: str = ""
    freed: int = 0

    @property
    def companions(self) -> list[Path]:
        return sorted({p for files in self.sidecars.values() for p in files} | set(self.others))

    @property
    def unrecognized(self) -> list[Path]:
        """Associated files of a type this tool does not know; compared by content like the others."""
        return [p for p in self.companions if not _is_recognized(p)]


@dataclass
class DuplicateGroup:
    sha256: str
    copies: list[RawCopy]


@dataclass
class DedupResult:
    root: Path
    raw_count: int
    raw_bytes: int
    groups: list[DuplicateGroup]
    orphans: list[Path]  # sidecars whose RAW was not found
    problems: list[tuple[Path, str]]
    freed: int

    def count(self, verdict: str) -> int:
        return sum(c.verdict == verdict for g in self.groups for c in g.copies)


# --------------------------------------------------------------------------- scanning
def _overlaps(a: Path, b: Path) -> bool:
    a, b = a.resolve(), b.resolve()
    return a == b or a in b.parents or b in a.parents


def check_paths(root: Path, output: Path, protected: Path | None) -> None:
    """Refuse the configured photo library and any report location inside the scanned folder."""
    if not root.is_dir():
        raise DedupError(f"不是目录: {root}")
    root = root.resolve()  # a symlink to the library is still the library
    if protected is not None and _overlaps(root, protected):
        raise DedupError(f"第一版只用于测试照片，不扫描配置里的原始照片库 (paths.source): {protected}")
    if is_under(output.resolve(), root):
        raise DedupError(f"报告不能写进被扫描的目录，请用 --output 指定其他位置: {output}")


def _walk(root: Path, problems: list[tuple[Path, str]]) -> dict[Path, list[Path]]:
    """Regular files per folder; symlinks, hidden entries and system folders are skipped."""
    folders: dict[Path, list[Path]] = {}

    def on_error(exc: OSError) -> None:
        problems.append((Path(exc.filename or root), f"无法读取目录: {exc.strerror}"))

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=on_error):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
        base = Path(dirpath)
        folders[base] = [
            base / n for n in sorted(filenames) if not n.startswith(".") and not (base / n).is_symlink()
        ]
    return folders


def _ext(path: Path) -> str:
    return path.suffix.lower().lstrip(".")


def _is_recognized(path: Path) -> bool:
    return _ext(path) in SIDECAR_EXTENSIONS or kind_of(_ext(path)) in IMAGE_KINDS


class _FolderIndex:
    """RAW files of one folder by lower-case name and stem."""

    def __init__(self, raws: list[RawCopy]) -> None:
        self.names: dict[str, list[RawCopy]] = defaultdict(list)
        self.stems: dict[str, list[RawCopy]] = defaultdict(list)
        for raw in raws:
            self.names[raw.path.name.lower()].append(raw)
            self.stems[raw.path.stem.lower()].append(raw)

    def owners(self, name: str) -> list[RawCopy]:
        """RAWs whose name or stem is the longest prefix of `name` that ends at a separator.

        IMG_1.CR3.acr -> IMG_1.CR3;  IMG_1.acr and IMG_1-edit.psd -> every RAW with the stem IMG_1.
        """
        name = name.lower()
        for end in range(len(name), 0, -1):
            if end < len(name) and name[end] not in SEPARATORS:
                continue
            found = self.names.get(name[:end]) or self.stems.get(name[:end])
            if found:
                return found
        return []

    def attach(self, path: Path) -> bool:
        """Attach a non-RAW file to its RAW(s); False when it belongs to none of them."""
        if _ext(path) in SIDECAR_EXTENSIONS and self._attach_edit(path):
            return True
        owners = self.owners(path.name)
        for raw in owners:
            raw.others.append(path)
        return bool(owners)

    def _attach_edit(self, path: Path) -> bool:
        target = path.stem.lower()  # IMG_1.CR2.xmp -> img_1.cr2;  IMG_1.xmp -> img_1
        inner = Path(target)
        owners, version = self.names.get(target), "0"
        if not owners and _ext(inner) in RAW_EXTENSIONS and (m := _VERSION_RE.match(inner.stem)):
            owners, version = self.names.get(f"{m['stem']}{inner.suffix}"), str(int(m["number"]))
        if not owners:
            owners, version = self.stems.get(target), "shared"  # Adobe style <stem>.xmp
        for raw in owners or []:
            raw.sidecars[version].append(path)
        return bool(owners)


def _collect(folders: dict[Path, list[Path]], problems: list[tuple[Path, str]]) -> tuple[list[RawCopy], list[Path]]:
    """All RAWs with their associated files, and the sidecars that belong to none."""
    raws: list[RawCopy] = []
    indexes: dict[Path, _FolderIndex] = {}
    for folder, files in folders.items():
        own: list[RawCopy] = []
        for path in files:
            if _ext(path) not in RAW_EXTENSIONS:
                continue
            try:
                own.append(RawCopy(path, path.stat()))
            except OSError as exc:
                problems.append((path, f"无法读取: {exc.strerror}"))
        indexes[folder] = _FolderIndex(own)
        raws.extend(own)

    orphans: list[Path] = []
    for folder, files in folders.items():
        # Exports and some editors' settings live in subfolders (darktable_exported/, CaptureOne/Settings/).
        nearest = [indexes[f] for f in (folder, *folder.parents) if f in indexes and indexes[f].names]
        for path in files:
            if _ext(path) in RAW_EXTENSIONS:
                continue
            if not any(index.attach(path) for index in nearest) and _ext(path) in SIDECAR_EXTENSIONS:
                orphans.append(path)
    return raws, orphans


# --------------------------------------------------------------------------- comparing
def _head(path: Path) -> bytes:
    with open(path, "rb") as fh:
        return fh.read(HEAD_BYTES)


def _stable_sha256(raw: RawCopy) -> str:
    digest = sha256_file(raw.path)
    now = raw.path.stat()
    if (now.st_size, now.st_mtime_ns) != (raw.stat.st_size, raw.stat.st_mtime_ns):
        raise OSError(0, "扫描期间文件发生了变化")
    return digest


def _partition(raws: Iterable[RawCopy], key: Any, problems: list[tuple[Path, str]]) -> list[tuple[Any, list[RawCopy]]]:
    """Group by `key(raw)` and drop groups of one; unreadable files become problems."""
    buckets: dict[Any, list[RawCopy]] = defaultdict(list)
    for raw in raws:
        try:
            buckets[key(raw)].append(raw)
        except OSError as exc:
            problems.append((raw.path, f"无法读取: {exc.strerror or exc}"))
    return [(k, v) for k, v in buckets.items() if len(v) > 1]


def _find_duplicates(raws: list[RawCopy], problems: list[tuple[Path, str]]) -> list[DuplicateGroup]:
    """Same size, then same first 64 KiB, then same sha256 of the whole file."""
    usable = []
    for raw in raws:
        if raw.stat.st_size:
            usable.append(raw)
        else:
            problems.append((raw.path, "空文件，可能已损坏，未参与查重"))
    groups = []
    for _, same_size in _partition(usable, lambda r: r.stat.st_size, problems):
        for _, same_head in _partition(same_size, lambda r: _head(r.path), problems):
            for sha, copies in _partition(same_head, _stable_sha256, problems):
                groups.append(DuplicateGroup(sha, copies))
    return groups


def _xmp_digest(path: Path) -> str:
    """Canonical XMP without timestamps, so re-importing a photo does not look like a new edit."""
    try:
        tree = ET.fromstring(path.read_bytes())
        for node in tree.iter():
            for name in [a for a in node.attrib if a.rpartition("}")[2] in _VOLATILE_XMP]:
                del node.attrib[name]
            for child in [c for c in node if str(c.tag).rpartition("}")[2] in _VOLATILE_XMP]:
                node.remove(child)
        return "xmp:" + ET.canonicalize(ET.tostring(tree, encoding="unicode"), strip_text=True)
    except (ET.ParseError, ValueError, LookupError):
        return sha256_file(path)


def _fingerprint(path: Path, problems: list[tuple[Path, str]]) -> str:
    try:
        return _xmp_digest(path) if _ext(path) == "xmp" else sha256_file(path)
    except OSError as exc:
        problems.append((path, f"无法读取，所属 RAW 按独有内容保留: {exc.strerror or exc}"))
        return f"unreadable:{path}"


def _signature(raw: RawCopy, problems: list[tuple[Path, str]]) -> frozenset[Hashable]:
    """One item per edit version (its sidecars taken together) and one per other associated file."""
    items: set[Hashable] = set()
    for files in raw.sidecars.values():
        items.add(tuple(sorted((_ext(p), _fingerprint(p, problems)) for p in files)))
    items.update(_fingerprint(p, problems) for p in raw.others)
    return frozenset(items)


def _judge(group: DuplicateGroup, root: Path, problems: list[tuple[Path, str]]) -> None:
    """Keep the copy with the most content; another copy is redundant only if a kept one has all of its content."""
    for raw in group.copies:
        raw.signature = _signature(raw, problems)
    group.copies.sort(key=lambda r: (-len(r.signature), len(r.path.name), len(r.path.parts), str(r.path)))
    kept: list[RawCopy] = []
    for raw in group.copies:
        cover = next((k for k in kept if raw.signature <= k.signature), None)
        if cover is not None:
            raw.verdict = REDUNDANT
            where = cover.path.relative_to(root)
            raw.reason = (f"RAW 与关联内容都已包含在 {where}" if raw.signature
                          else f"没有关联文件，RAW 与 {where} 完全相同")
        elif kept:
            raw.verdict = KEEP_EDITS
            raw.reason = "RAW 相同，但带有其他保留副本没有的修图记录或关联文件"
            kept.append(raw)
        else:
            raw.verdict = KEEP
            raw.reason = "关联内容最完整的一份" if raw.signature else "各副本都没有关联文件，保留路径最简单的一份"
            kept.append(raw)


def _measure(groups: list[DuplicateGroup], raws: list[RawCopy], problems: list[tuple[Path, str]]) -> int:
    """Bytes freed if every redundant copy went away.

    A companion shared with a RAW that stays is not counted, nor is a hard link whose data has another link
    that stays.
    """
    owners: dict[Path, list[RawCopy]] = defaultdict(list)
    for raw in raws:
        for path in raw.companions:
            owners[path].append(raw)

    removable: dict[Path, RawCopy] = {}
    for group in groups:
        for raw in group.copies:
            if raw.verdict != REDUNDANT:
                continue
            removable[raw.path] = raw
            for path in raw.companions:
                if all(o.verdict == REDUNDANT for o in owners[path]):
                    removable.setdefault(path, raw)

    links: dict[Hashable, list[tuple[RawCopy, os.stat_result]]] = defaultdict(list)
    for path, raw in removable.items():
        try:
            st = path.stat()
        except OSError as exc:
            problems.append((path, f"无法读取: {exc.strerror or exc}"))
            continue
        links[(st.st_dev, st.st_ino) if st.st_nlink > 1 else path].append((raw, st))
    total = 0
    for entries in links.values():
        raw, st = entries[0]
        if len(entries) >= st.st_nlink:
            raw.freed += st.st_size
            total += st.st_size
    return total


def scan(root: Path) -> DedupResult:
    """Analyse `root` without changing anything in it."""
    root = root.resolve()
    problems: list[tuple[Path, str]] = []
    raws, orphans = _collect(_walk(root, problems), problems)
    groups = _find_duplicates(raws, problems)
    for group in groups:
        _judge(group, root, problems)
    freed = _measure(groups, raws, problems)
    groups.sort(key=lambda g: (-sum(c.freed for c in g.copies), str(g.copies[0].path)))
    return DedupResult(root, len(raws), sum(r.stat.st_size for r in raws), groups, orphans, problems, freed)


# --------------------------------------------------------------------------- report
def to_dict(result: DedupResult) -> dict[str, Any]:
    def rel(path: Path) -> str:
        return os.fsencode(os.path.relpath(path, result.root)).decode("utf-8", "replace")

    return {
        "root": os.fsencode(result.root).decode("utf-8", "replace"),
        "raw_count": result.raw_count,
        "raw_bytes": result.raw_bytes,
        "reclaimable_bytes": result.freed,
        "groups": [
            {
                "sha256": g.sha256,
                "copies": [
                    {
                        "path": rel(c.path), "size": c.stat.st_size, "verdict": c.verdict, "reason": c.reason,
                        "reclaimable_bytes": c.freed, "edit_versions": len(c.sidecars),
                        "companions": [rel(p) for p in c.companions],
                        "unrecognized": [rel(p) for p in c.unrecognized],
                    }
                    for c in g.copies
                ],
            }
            for g in result.groups
        ],
        "orphan_sidecars": [rel(p) for p in result.orphans],
        "problems": [{"path": rel(p), "error": msg} for p, msg in result.problems],
    }


def build_html(result: DedupResult) -> str:
    data = to_dict(result)
    out = [
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>RAW 查重报告</title><style>{_CSS}</style></head><body><div class=\"wrap\">",
        "<h1>RAW 查重报告</h1>",
        '<div class="card kv"><strong>只读报告：没有删除、移动或修改任何照片。</strong><br>',
        f'<span>目录：<code>{_e(data["root"])}</code></span><br>',
        f'<span>RAW {result.raw_count} 个，共 {_fmt_bytes(result.raw_bytes)}</span>',
        f"<span>重复组 {len(result.groups)}</span>",
        f"<span>可释放副本 {result.count(REDUNDANT)}</span>",
        f"<span>因内容独有而保留 {result.count(KEEP_EDITS)}</span><br>",
        f'<span class="ok"><strong>可节省 {_fmt_bytes(result.freed)}</strong></span></div>',
    ]
    for n, group in enumerate(data["groups"], 1):
        out.append(f'<h2>第 {n} 组：{len(group["copies"])} 份相同的 RAW</h2><div class="card"><table>'
                   '<tr><th>建议</th><th>文件</th><th>理由</th><th class="n">可节省</th></tr>')
        for c in group["copies"]:
            unknown = set(c["unrecognized"])
            files = "".join(f"<br><code>{_e(p)}</code>{'（未识别的附属文件）' if p in unknown else ''}"
                            for p in c["companions"])
            detail = f'<div class="muted">关联文件：{files}</div>' if files else '<div class="muted">无关联文件</div>'
            cls = "" if c["verdict"] == REDUNDANT else ' class="ok"'
            name = f'<code>{_e(c["path"])}</code> <span class="muted">{_fmt_bytes(c["size"])}</span>'
            out.append(f'<tr><td{cls}>{_VERDICT_LABELS[c["verdict"]]}</td><td>{name}{detail}</td>'
                       f'<td>{_e(c["reason"])}</td><td class="n">{_fmt_bytes(c["reclaimable_bytes"])}</td></tr>')
        out.append(f'</table><p class="muted">SHA-256 <code>{group["sha256"]}</code></p></div>')
    if not result.groups:
        out.append('<h2>重复组</h2><div class="card">没有发现内容完全相同的 RAW。</div>')
    if data["orphan_sidecars"]:
        out.append(f'<h2>找不到对应 RAW 的修图记录（{len(result.orphans)}）</h2><div class="card">')
        out.extend(f"<code>{_e(p)}</code><br>" for p in data["orphan_sidecars"])
        out.append("</div>")
    if data["problems"]:
        out.append(f'<h2>需要检查（{len(result.problems)}）</h2><div class="card"><table>')
        out.extend(f'<tr><td><code>{_e(p["path"])}</code></td><td class="bad">{_e(p["error"])}</td></tr>'
                   for p in data["problems"])
        out.append("</table></div>")
    out.append('<p class="muted">只有内容逐字节相同的 RAW 才算重复，连拍和相似照片不算。'
               "可节省空间按“可释放”的副本全部处理后计算；硬链接不重复计算。</p></div></body></html>")
    return "".join(out)


def write(result: DedupResult, output: Path) -> tuple[Path, Path]:
    """Write dedup-<timestamp>.html and .json into `output`; returns both paths."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    html_path, json_path = output / f"dedup-{stamp}.html", output / f"dedup-{stamp}.json"
    atomic_write_bytes(html_path, build_html(result).encode())
    atomic_write_bytes(json_path, json.dumps(to_dict(result), ensure_ascii=False, indent=2).encode())
    return html_path, json_path
