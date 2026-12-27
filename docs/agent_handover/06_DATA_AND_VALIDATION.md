# Data and validation

## Datasets

| Dataset | Where | Provenance | Status |
|---|---|---|---|
| Test images | Generated in `tests/conftest.py` | Synthetic, seeded | IMPLEMENTED |
| Owner's library, about 1 TB | Owner's external drive | Personal photos | Never accessed by the project, as far as records show |
| Dedup test set, 20 to 50 RAWs | Not provided | Copies of real files | Blocked on the owner |
| Trial set, a few hundred photos | Not provided | Copies of real files | Blocked on the owner |
| Keep/reject labels, 168 photos | Owner's machine, Label Studio exports | The owner's own judgement: 68 keep, 94 reject, 6 review | Not in this repository; personal data, do not commit |

No dataset, model or generated artifact is tracked in Git.

## Database

`<work>/afterglow.db`, SQLite in WAL mode. The schema is at the top of `afterglow/state.py`.

| Table | Holds | Key points |
|---|---|---|
| `files` | One row per source file | `path` is unique. `pair_id` links a camera JPEG to its RAW. `missing` marks vanished files |
| `steps` | Status per file and stage | `pending`, `done`, `failed`, `skipped`; error text and attempts |
| `analysis` | Culling results | `quality`, `pick`, `reject_reason`, burst fields |
| `groups`, `group_members` | Events, sequences, bursts, duplicates, people | `kind` tells them apart; details in JSON `meta` |
| `tags`, `descriptions` | Model output | Caption, scene, style, model name |
| `outputs` | Generated files | `kind` is `export`, `straighten`, `crop`, `enhance`, `xmp`, a merge kind and others |
| `runs` | One row per run | Totals and a note about aborts |
| `undo_log` | Every reversible action | Written before the action |
| `kv` | Schema version, backup time, held items, Immich ids and signatures, run progress | |

Provenance per photo: `sha256` identifies the content, `captured_src` says where the capture time came from,
`descriptions.model` names the tagger, and `outputs.params` records preset, grade, crop and enhancement settings.

**There is no migration code.** `SCHEMA_VERSION` is 1. A database from a newer version is refused, but nothing upgrades an
old one, and `CREATE TABLE IF NOT EXISTS` does not add columns. Write a migration before the first schema change that
follows a real run.

Times are stored in UTC, with the zone problem described as Q6 in [03](03_DEVELOPMENT_STATUS.md).

## Files on disk

| Location | Content | Safe to delete? |
|---|---|---|
| `<work>/previews/` | JPEG previews by sha256 | Costly: re-index needed |
| `<work>/cache/` | Merge inputs and other scratch | Yes |
| `<work>/undo/` | Versions overwritten by a run | **No**, undo needs them |
| `<work>/reports/`, `<work>/logs/` | HTML reports, logs | Yes |
| `output/exports`, `crops`, `enhanced`, `merged` | Generated images | Regenerable |
| `output/xmp/` | Sidecars | Covered by undo |
| `organized/` | The library tree. With `copy_picks`, picks are real copies | Use `afterglow undo` instead |

## Dedup report

`dedup-<time>.html` and a `.json` with the same data. Verdicts per copy:

| Verdict | Meaning |
|---|---|
| `keep` | The copy with the most associated content |
| `redundant` | Byte-identical, and everything attached to it also exists with one kept copy |
| `keep_edits` | Byte-identical, but it has edits or files found nowhere else |

Space saved counts `redundant` copies only. Exit code 2 means some files need checking by hand.

## Validation record

Run in a Linux container on 2026-12-27, on `f8e8639`:

| Check | Result |
|---|---|
| `pytest -q` | **306 passed**, 35.5 s |
| `ruff check .` | Passed |
| `bash -n` on `install.sh`, `setup-lumen.sh`, `download.sh`, `count_library.sh` | Passed |
| GitHub CI on `f8e8639` | Passed |
| `--help` for all 12 commands | Exit code 0 |
| `run --dry-run` on 6 synthetic files | Exit code 0, no work folder created |
| `doctor` without exiftool and rsync | Exit code 3, as designed |
| `dedup` on two identical fake RAWs | One group, one redundant copy, exit code 0 |
| `dedup` on `paths.source` | Refused, exit code 1 |
| `dashboard` static page | Written |
| Known-problem scripts | See "Checked" in [03](03_DEVELOPMENT_STATUS.md#open-problems) |

### What has not been validated

- A full `afterglow run` was not part of this audit's smoke checks; `tests/test_recovery.py` runs the pipeline end to end
  with fakes.
- Real RAW decoding, real EXIF, real darktable or Lightroom sidecars.
- LUMEN, `llama-server`, Immich, systemd, udev, the installer, the GPU.
- Any quality measure: no accuracy figure exists for culling, grouping, tagging or grading.
- Speed. The "3 to 5 days for 1 TB" in the README is an estimate, not a measurement.

## Benchmarks

`scripts/bench_models.py` measures seconds per image, valid-JSON rate and tag agreement between models. It has no
recorded results. It does not measure whether the tags are right.
