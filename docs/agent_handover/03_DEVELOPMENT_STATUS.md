# Development status

As of 2026-12-27, `main` at `f8e8639`.

## Timeline

| Date | Commits | What |
|---|---|---|
| 2026-11-09 | `0a23a94` to `c4a9628` | Contract, full pipeline, two review passes, "v0.2" (person albums, model-based grading, reports) |
| 2026-12-27 | PR #1 (`260aad0`, `fc38f7a`) | `afterglow dedup` |
| 2026-12-27 | PR #2 (`67a9db4`, `f16c58b`, `153d667`) | `afterglow dashboard`, `plan.toml` |
| 2026-12-27 | PR #3 (`7aa6272`, `9a1cc39`) | Ten fixes to retry, undo, backup and dry run; run lock; CI |

At the audit there were no open pull requests and no GitHub issues.

## Feature status

| Feature | Status | Evidence and gap |
|---|---|---|
| Ten-stage pipeline | IMPLEMENTED | `afterglow/stages/`. Never run on real photos or services |
| Undo, redo, resume, run lock | IMPLEMENTED | `tests/test_recovery.py` uses the real database and pipeline |
| Dry run | IMPLEMENTED | Smoke-tested at the audit; wrote nothing |
| Model tagging, event naming, grading | IMPLEMENTED | Tested with a fake server only |
| Reports, e-mail, notify command | IMPLEMENTED | Sending was tested with fakes only |
| Dashboard | IMPLEMENTED | Checked with simulated data only |
| RAW duplicate report | IMPLEMENTED | Simulated files only. No real RAW or darktable sidecars yet |
| HEIC phone photos | **PARTIAL** | Accepted by the config, but the needed package is not a dependency. See Q1 |
| Bursts, focus stacks, HDR, panorama | **PARTIAL** | Detection has known errors and merged images are never published. See Q2 to Q5 |
| Smart cropping | **PARTIAL** | Always centred. See Q9 |
| Optional 35B model for event names | **PARTIAL** | Client and service exist. Afterglow does not start the service; the owner chose to use the 4B model only |
| Installer, systemd, udev, Immich compose | **PARTIAL** | Written and syntax-checked. No record of ever being run |
| Keep/reject classifier | **PLANNED** here | A prototype exists outside this repository. See below |
| Protection rules for commercial projects and composite sequences | **PLANNED** | No code |
| Immich action tags | **PLANNED** | No code |
| darktable preview comparison in dedup | **PLANNED**, not agreed | Explicitly left out of v1 |
| Any run on the owner's machine | **UNKNOWN** | No record found. Ask the owner |

## Open problems

### Photo quality and data correctness

"Reproduced" means a small script on synthetic input showed it on `f8e8639` during this audit. The scripts were
throwaway, so each fix needs its own regression test.

| ID | Problem | Where | Checked |
|---|---|---|---|
| Q1 | **HEIC files cannot be read after a normal install.** `pillow_heif` is optional in the code, but neither `pyproject.toml` nor `deploy/install.sh` installs it. Each HEIC photo fails `index` and is retried and fails on every run | `afterglow/util/images.py`, `pyproject.toml` | Pillow has no HEIC reader in the project's environment; loading a minimal HEIC-headed file raised `UnidentifiedImageError` |
| Q2 | Ordinary bursts without focus-distance data are treated as focus stacks and merged | `Group._focus` in `afterglow/stages/group.py` | Reproduced |
| Q3 | Merged HDR, focus and panorama images are written to `output/merged/` but never reach the library or Immich | `Publish._link_exports` in `afterglow/stages/publish.py` reads only per-file `export` outputs | Read in code |
| Q4 | HDR brackets made with manual shutter are missed when the camera writes exposure bias 0 | `Group._hdr` | Reproduced; detected when bias is absent |
| Q5 | A burst that crosses a batch boundary is split, so each part keeps a pick | `Cull._bursts` in `afterglow/stages/cull.py` works per batch | Reproduced: 1 pick in one batch, 2 picks in two |
| Q6 | Capture times mix zones. A time with an offset is converted to UTC; a camera time without one is treated as already UTC. Phone and camera photos of the same moment can differ by the offset | `parse_exif_datetime` in `afterglow/util/exif.py` | Reproduced |
| Q7 | A file edited in place is re-indexed but not culled, tagged or exported again | `Index.discover` resets only the `index` step | Read in code |
| Q8 | When the first of two identical files is deleted, the survivor stays marked `duplicate` and is never picked. **Fix before anyone deletes files based on a dedup report** | `Index._mark_duplicate` in `afterglow/stages/index.py` | Reproduced |
| Q9 | Crops are always centred: `opencv-python-headless` has no `cv2.saliency`, and the face-box fallback in the contract is not implemented | `saliency_center` in `afterglow/util/images.py` | Reproduced with OpenCV 5.1.0 |
| Q10 | Straightened exports lose all EXIF. Crops, enhanced and merged files are saved the same way | `save_jpeg` in `afterglow/util/images.py` | Reproduced for `save_jpeg` |
| Q11 | Two RAWs in one folder with the same stem and different extensions export to the same path | `export_path` in `afterglow/stages/process.py` | Reproduced |

### Operational risks

Read from code or configuration; none was reproduced on a real machine.

| ID | Risk | Where |
|---|---|---|
| R1 | The installer enables a nightly run at 03:17 and a rule that starts a run for **any** labelled USB filesystem. Turn both off before a trial | `deploy/install.sh`, `deploy/systemd/99-afterglow-usb.rules` |
| R2 | Exit code 2 covers failed files, aborted stages and a refused lock. The services set `SuccessExitStatus=2`, so systemd shows all three as success | `deploy/systemd/afterglow-nightly.service`, `afterglow-run@.service` |
| R3 | The vision model stays loaded while LUMEN uses the GPU. The total may exceed 8 GB | `afterglow-llm.service`, `afterglow/gpu_lock.py` |
| R4 | Four model checksums are placeholders. The first download is trusted, and the script then edits the tracked `models.lock` | `deploy/models/models.lock`, `download.sh` |
| R5 | The Immich server is pinned to v3 while other images come from the newest official compose file; two people endpoints are marked unverified | `deploy/immich/docker-compose.yml`, `afterglow/integrations/immich.py` |
| R6 | Descriptions typed by hand in Immich are overwritten. The old text is logged and can be undone | `Publish._immich_metadata` |
| R7 | `afterglow retry` resets steps before it takes the run lock, so it can touch a database another run is using | `cmd_retry` in `afterglow/cli.py` |
| R8 | Move mode falls back to symlinks when the last verified backup is over 24 h old, which a multi-day first run can exceed | `Publish._effective_mode` |
| R9 | `watch` only checks for a stop request between runs. A stop during a long run waits until systemd's stop timeout kills it | `afterglow/watch.py`, `afterglow-watch.service` |
| R10 | No Python lock file: installs resolve to whatever is newest | `pyproject.toml` |

## Documentation that contradicts the code

Left unchanged, because the handover task allowed no edits outside its own files.

| Document says | Code does |
|---|---|
| README "186 tests" | 306 |
| README, CONTRIBUTING, ARCHITECTURE list nine stages | Ten; `people` was added |
| README heading and ARCHITECTURE "v0.2" | `pyproject.toml` and `__version__` say 0.1.0 |
| ARCHITECTURE §2 `organize.mode = "symlink"`; compose comment calls symlink the default | Default is `copy_picks` in `config.py` and the example config |
| ARCHITECTURE §5 and the example config compare the **short** side with `min_long_edge` | `cull.py` compares the **long** side. The key name agrees with the code |
| ARCHITECTURE §1 file tree | Omits `run_lock.py`, `report.py`, `stages/people.py`, and the newer CLI commands |
| ARCHITECTURE §5 crop falls back to the face box | Not implemented (Q9) |
| ARCHITECTURE §2 `include_ext` includes HEIC | Not readable by default (Q1) |
| Comment in `understand.py` says failed files wait for `afterglow retry` | The next run retries them |
| Comment in `afterglow-brain.service` says Afterglow starts it | It does not. README item 6 is right |

## Work that exists outside this repository

A prototype named `keep-classifier` learns the owner's keep/reject choices. It contains a slim Label Studio form, one
script with `inspect`, `train` and `predict`, and a README. It uses frozen SigLIP 2 image embeddings with a small
classifier on top. It only reads photos and writes result files.

- **Location**: delivered to the owner, meant for the `afterglow-labeling` folder on the Ubuntu machine. A new agent
  cannot reach it and must ask the owner for a copy.
- **Data**: 168 labelled photos (68 keep, 94 reject, 6 review).
- **Result on those labels**: UNKNOWN. It was tested on simulated data only, and no training report was found.
- **Known limit** (from its README): it sees 224-pixel images, so it is weak on slight blur and cannot judge which of
  several similar photos is best.
