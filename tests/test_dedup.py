"""Duplicate RAW report: matching, edit protection, space estimate and the read-only guarantee."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from afterglow import cli, dedup

RAW = b"RAW-DATA" * 20_000  # larger than the 64 KiB head


@pytest.fixture(autouse=True)
def no_user_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("afterglow.config.DEFAULT_LOCATIONS", ())
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "photos"
    folder.mkdir()
    return folder


def put(root: Path, name: str, data: bytes | str = RAW) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    return path


def xmp(exposure: str = "0", stamp: str = "1", derived: str = "a.CR2") -> str:
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description xmlns:darktable="http://darktable.sf.net/" xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/" '
        f'darktable:import_timestamp="{stamp}" darktable:change_timestamp="{stamp}" xmpMM:DerivedFrom="{derived}">'
        f'<darktable:history><rdf:Seq><rdf:li darktable:params="{exposure}"/></rdf:Seq></darktable:history>'
        "</rdf:Description></rdf:RDF></x:xmpmeta>"
    )


def verdicts(result: dedup.DedupResult) -> dict[str, str]:
    return {str(c.path.relative_to(result.root)): c.verdict for g in result.groups for c in g.copies}


def companions(result: dedup.DedupResult, name: str) -> set[str]:
    copy = next(c for g in result.groups for c in g.copies if str(c.path.relative_to(result.root)) == name)
    return {str(p.relative_to(result.root)) for p in copy.companions}


def test_only_identical_raw_files_are_duplicates(root: Path) -> None:
    put(root, "a/IMG_1.CR2")
    put(root, "b/renamed.cr2")
    put(root, "a/IMG_2.CR2", RAW[:-1] + b"x")  # same size and head, different tail (burst neighbour)
    put(root, "a/x.jpg", b"same")
    put(root, "b/y.jpg", b"same")
    result = dedup.scan(root)
    assert result.raw_count == 3
    assert verdicts(result) == {"a/IMG_1.CR2": dedup.KEEP, "b/renamed.cr2": dedup.REDUNDANT}
    assert result.freed == len(RAW)


def test_copy_with_edits_wins_over_plain_copy(root: Path) -> None:
    put(root, "a/IMG_1.CR2")
    put(root, "backup/2024/IMG_1.CR2")
    put(root, "backup/2024/IMG_1.CR2.xmp", xmp("5"))
    assert verdicts(dedup.scan(root)) == {
        "backup/2024/IMG_1.CR2": dedup.KEEP, "a/IMG_1.CR2": dedup.REDUNDANT,
    }


def test_different_edits_keep_both_and_free_nothing(root: Path) -> None:
    for folder, exposure in (("a", "1"), ("b", "2")):
        put(root, f"{folder}/IMG_1.CR2")
        put(root, f"{folder}/IMG_1.CR2.xmp", xmp(exposure))
    result = dedup.scan(root)
    assert sorted(verdicts(result).values()) == [dedup.KEEP, dedup.KEEP_EDITS]
    assert result.freed == 0


def test_same_edit_with_other_timestamps_is_redundant(root: Path) -> None:
    put(root, "a/IMG_1.CR2")
    put(root, "a/IMG_1.CR2.xmp", xmp("1", stamp="100"))
    put(root, "b/IMG_1 (1).CR2")
    side = put(root, "b/IMG_1 (1).CR2.xmp", xmp("1", stamp="200", derived="IMG_1 (1).CR2"))
    result = dedup.scan(root)
    assert verdicts(result) == {"a/IMG_1.CR2": dedup.KEEP, "b/IMG_1 (1).CR2": dedup.REDUNDANT}
    assert result.freed == len(RAW) + side.stat().st_size


def test_extra_darktable_version_and_mask_are_protected(root: Path) -> None:
    for folder in ("a", "b"):
        put(root, f"{folder}/IMG_1.CR2")
        put(root, f"{folder}/IMG_1.CR2.xmp", xmp("1"))
        put(root, f"{folder}/IMG_1_01.CR2.xmp", xmp("2"))
        put(root, f"{folder}/IMG_1_01.CR2.dtdata", f"mask-{folder}")
    result = dedup.scan(root)
    assert sorted(verdicts(result).values()) == [dedup.KEEP, dedup.KEEP_EDITS]
    assert "a/IMG_1_01.CR2.dtdata" in companions(result, "a/IMG_1.CR2")


def test_numbered_sidecar_belongs_to_real_raw_of_that_name(root: Path) -> None:
    put(root, "IMG_1.CR2")
    put(root, "IMG_1_01.CR2")
    put(root, "IMG_1_01.CR2.xmp", xmp("1"))
    result = dedup.scan(root)
    assert companions(result, "IMG_1.CR2") == set()
    assert companions(result, "IMG_1_01.CR2") == {"IMG_1_01.CR2.xmp"}


def test_exports_use_longest_stem_and_export_folder(root: Path) -> None:
    put(root, "a/IMG_1.CR2")
    put(root, "a/IMG_1_2.CR2")
    put(root, "a/IMG_1_2-web.jpg", b"web")
    put(root, "a/IMG_1.xmp", xmp("1"))
    put(root, "a/darktable_exported/IMG_1.jpg", b"export")
    result = dedup.scan(root)
    assert companions(result, "a/IMG_1.CR2") == {"a/IMG_1.xmp", "a/darktable_exported/IMG_1.jpg"}
    assert companions(result, "a/IMG_1_2.CR2") == {"a/IMG_1_2-web.jpg"}
    assert dedup.KEEP_EDITS in verdicts(result).values()


def test_companion_shared_with_a_kept_raw_is_not_counted(root: Path) -> None:
    put(root, "a/IMG_1.CR2")
    put(root, "a/IMG_1.jpg", b"jpeg")
    put(root, "b/IMG_1.CR2")
    put(root, "b/IMG_1.jpg", b"jpeg")
    put(root, "b/IMG_1.DNG", b"another raw")
    result = dedup.scan(root)
    assert verdicts(result)["b/IMG_1.CR2"] == dedup.REDUNDANT
    assert result.freed == len(RAW)


def test_hard_links_free_nothing(root: Path) -> None:
    first = put(root, "IMG_1.CR2")
    os.link(first, root / "IMG_1_copy.CR2")
    result = dedup.scan(root)
    assert result.freed == 0
    assert len(result.groups) == 1


def test_unreadable_companion_protects_its_raw(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(root, "a/IMG_1.CR2")
    put(root, "b/IMG_1.CR2")
    bad = put(root, "b/IMG_1.CR2.dtdata", b"mask")
    put(root, "a/IMG_1.CR2.dtdata", b"mask")
    real = dedup.sha256_file

    def flaky(path: Path) -> str:
        if Path(path).name == bad.name and Path(path).parent.name == "b":
            raise OSError(5, "I/O error")
        return real(path)

    monkeypatch.setattr(dedup, "sha256_file", flaky)
    result = dedup.scan(root)
    assert dedup.REDUNDANT not in verdicts(result).values()
    assert [p for p, _ in result.problems] == [bad]


def test_empty_files_symlinks_and_orphans(root: Path) -> None:
    put(root, "IMG_1.CR2", b"")
    put(root, "IMG_2.CR2", b"")
    target = put(root, "IMG_3.CR2")
    (root / "link.CR2").symlink_to(target)
    put(root, "gone.CR2.xmp", xmp())
    result = dedup.scan(root)
    assert result.groups == []
    assert len(result.problems) == 2
    assert [p.name for p in result.orphans] == ["gone.CR2.xmp"]


def test_cli_writes_reports_and_leaves_photos_untouched(root: Path, tmp_path: Path) -> None:
    put(root, "a/IMG_1.CR2")
    put(root, "b/<b>IMG_1.CR2")
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}
    assert cli.main(["dedup", str(root), "--output", str(tmp_path / "out")]) == cli.EXIT_OK
    assert {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()} == before
    (page,) = (tmp_path / "out").glob("*.html")
    (data,) = (tmp_path / "out").glob("*.json")
    assert "&lt;b&gt;IMG_1.CR2" in page.read_text(encoding="utf-8")
    assert json.loads(data.read_text(encoding="utf-8"))["reclaimable_bytes"] == len(RAW)


def test_cli_refuses_library_and_output_inside_folder(root: Path, tmp_path: Path) -> None:
    put(root, "a/IMG_1.CR2")
    config = tmp_path / "afterglow.toml"
    config.write_text(f'[paths]\nsource = "{root}"\n', encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(root)
    for folder in (root, root / "a", tmp_path, link):
        args = ["dedup", str(folder), "--output", str(tmp_path.parent / "never"), "--config", str(config)]
        assert cli.main(args) == cli.EXIT_CONFIG
    assert cli.main(["dedup", str(root), "--output", str(root / "out")]) == cli.EXIT_CONFIG
    assert not (root / "out").exists()
