# Next actions

Ordered. IDs such as Q8 and R2 refer to
[`docs/agent_handover/03_DEVELOPMENT_STATUS.md`](docs/agent_handover/03_DEVELOPMENT_STATUS.md). Every code change also
needs `ruff check .` and `pytest -q` to pass, and `ARCHITECTURE.md` updated first if behaviour changes.

## A. Blocked on the owner

### A1. Trial of the duplicate report

- **Needs**: 20 to 50 **copied** RAWs in a separate folder, including real duplicates, darktable edits and exports.
- **Files**: `afterglow/dedup.py`, `tests/test_dedup.py`, contract §12.
- **Run**: record checksums first (`find FOLDER -type f -exec sha256sum {} + | sort > before.txt`), then
  `afterglow dedup FOLDER --output REPORT_DIR`, then compare checksums.
- **Done when**: checksums are identical; the owner has checked every row; no copy worth keeping is marked `redundant`.
  Each wrong verdict becomes a synthetic regression test.

### A2. Trial of the pipeline on copies

- **Needs**: a few hundred copied photos (bursts, brackets, phone, HEIC, video, edited RAWs) and the Ubuntu machine.
  B1 to B3 should land first.
- **Files**: `deploy/install.sh`, `config/afterglow.example.toml`, `docs/agent_handover/05_ENVIRONMENT.md`.
- **Steps**:
  1. Install, then **turn off the nightly timer and the USB rule** (commands in 05).
  2. Use a trial config: `paths.source` is the copy, all other paths are separate folders, and `gpu.lock_file` and
     `lumen.library_db` are set too.
  3. `afterglow doctor`, then `afterglow run --dry-run`, then `afterglow run --only ONE_PHOTO`, then `afterglow run`.
  4. Test `afterglow undo --last --dry-run`, then `afterglow undo --last`.
  5. Measure speed with `afterglow bench` and watch memory with `nvidia-smi`.
- **Done when**: source checksums are unchanged, each failure is explained, time per photo and peak GPU memory are
  written down, and undo restores the previous tree.

## B. Can start now

### B1. Survivor of a deleted duplicate stays rejected (Q8)

- **Files**: `afterglow/stages/index.py` (`_mark_duplicate`, `discover`), `tests/test_stage_index.py`,
  `tests/test_recovery.py`.
- **Done when**: after the original is deleted and a new run finishes, the remaining copy is no longer `duplicate`, is
  culled, and can be published. Two copies that both exist still give one original.

### B2. HEIC photos cannot be read (Q1)

- **Files**: `pyproject.toml`, `afterglow/util/images.py`, `afterglow/cli.py` (`doctor`), `tests/test_images.py`.
- **Approach**: add `pillow-heif` as a dependency. Check its licence and that wheels exist for Python 3.12.
- **Done when**: a HEIC file generated in a test gets a preview, and `doctor` reports whether HEIC is supported.

### B3. Time zones (Q6)

- **Depends on**: the owner's answer on the default zone. Suggested default: a `timezone` config key, falling back to the
  machine's zone.
- **Files**: `afterglow/util/exif.py`, `afterglow/config.py`, `config/afterglow.example.toml`, `tests/test_exif.py`.
- **Done when**: a phone photo with an offset and a camera photo without one, taken at the same moment, get the same
  `captured_at`, in summer and in winter.

### B4. Sequence detection (Q2, Q4, Q5)

- **Files**: `afterglow/stages/group.py`, `afterglow/stages/cull.py`, `tests/test_stage_group.py`,
  `tests/test_stage_cull.py`.
- **Done when**: a burst without focus data is not a focus stack; a manual shutter bracket with bias 0 is HDR; a burst
  gives the same picks for any batch size.

### B5. Export correctness (Q7, Q10, Q11)

- **Files**: `afterglow/stages/index.py`, `afterglow/stages/process.py`, `afterglow/util/images.py`,
  `tests/test_stage_process.py`.
- **Done when**: a file edited in place goes through later stages again; straightened exports keep capture time, camera
  and GPS, with orientation and size correct; two RAWs with the same stem get different export paths.

### B6. Merged images and crops (Q3, Q9)

- **Depends on**: B4, otherwise wrong merges would be published.
- **Files**: `afterglow/stages/merge.py`, `afterglow/stages/publish.py`, `afterglow/util/images.py`.
- **Done when**: a merged image appears in its event folder and undo removes it; crops follow a face or subject that is
  off centre.

### B7. Operational fixes (R2, R7)

- **Files**: `afterglow/cli.py`, `afterglow/pipeline.py`, `deploy/systemd/*.service`, `tests/test_cli.py`.
- **Done when**: an aborted run shows as failed in systemd while single failed files do not; `retry` changes nothing if
  another run holds the lock.

### B8. Correct the existing documents

- **Files**: `README.md`, `ARCHITECTURE.md`, `CONTRIBUTING.md`, `config/afterglow.example.toml`, comments in
  `deploy/immich/docker-compose.yml`, `deploy/systemd/afterglow-brain.service`, `afterglow/stages/understand.py`.
- **Done when**: every row of "Documentation that contradicts the code" in 03 is resolved. For `min_long_edge`, confirm
  with the owner which side is meant.

## C. After the trial (A2) passes

| ID | Action | Depends on | Done when |
|---|---|---|---|
| C1 | Obtain the `keep-classifier` files and training report; decide where the code lives | Owner | Files are available, and wrong rejections on unseen photos are known |
| C2 | Protection rules for commercial projects and composite sequences | Design in `ARCHITECTURE.md` | Photos in protected folders are never rejected |
| C3 | Immich action tags | Verified Immich endpoints | Each tag triggers its action once, and undo works |
| C4 | Classifier in `cull` | C1, C2 | Scores are visible first; rejecting is off by default |
| C5 | Dependency lock and database migration | None | Installs are repeatable; an old database upgrades in a test |
| C6 | Full library, one folder batch at a time | Everything above, independent backup confirmed | The owner accepts each batch |
