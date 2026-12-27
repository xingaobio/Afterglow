# Codebase map

About 7,800 lines of Python in `afterglow/` and 5,100 in `tests/`, plus shell deployment scripts. No generated or vendored code is tracked.

## Entry points

| Entry | Location |
|---|---|
| `afterglow` command | `afterglow/cli.py`, `main()`; declared in `pyproject.toml` |
| Pipeline | `afterglow/pipeline.py`, `run()` |
| Stage registry | `load_stages()` in `afterglow/pipeline.py`; each stage module exports `STAGE` |
| Installer | `deploy/install.sh` |
| CI | `.github/workflows/ci.yml` |

## Root

| Path | Purpose |
|---|---|
| `ARCHITECTURE.md` | The contract, in Chinese. Edit it before changing behaviour |
| `README.md` | User guide, Chinese with an English summary |
| `CONTRIBUTING.md` | Workflow, quality gates, how to fake LUMEN |
| `plan.toml` | Project plan shown on the dashboard. **Update it when the plan changes** |
| `config/afterglow.example.toml` | Every config key with comments. Must match `afterglow/config.py` |
| `CLAUDE.md`, `CURRENT_STATE.md`, `NEXT_ACTIONS.md`, `docs/agent_handover/` | Agent handover |

## `afterglow/` core

| File | Responsibility | Note |
|---|---|---|
| `cli.py` | Commands, exit codes, `doctor` | |
| `config.py` | Frozen dataclasses, TOML loading, `validate()` | Unknown keys are errors |
| `context.py` | `Context`: config, state, run id, lazily built clients | |
| `state.py` | SQLite schema and **all SQL** | Largest file, 841 lines |
| `pipeline.py` | Ordering, batching, retries, dry run | |
| `undo.py` | Undo log and replay | Safety-critical |
| `run_lock.py` | One run per work folder; fails at once | |
| `gpu_lock.py` | One GPU user at a time; waits up to an hour | |
| `watch.py` | Polling loop | |
| `report.py` | Per-run HTML report, e-mail, notify command | |
| `dashboard.py` | Status page and local server | |
| `dedup.py` | RAW duplicate report | Safety-critical: its verdicts guide manual deletion |

## `afterglow/stages/`

`base.py` holds `FileRecord`, `StepOutcome`, `Stage` and `STAGE_ORDER`. The other ten files are one stage each and carry
the stage's name. `publish.py` (471 lines) is the most complex: placement, naming, export links, Immich sync.

## `afterglow/integrations/` and `afterglow/util/`

| File | Responsibility |
|---|---|
| `integrations/lumen.py` | `LumenCLI` (subprocess) and `LumenLib` (direct import) |
| `integrations/llm.py` | Vision tagging, event naming, grading; cleans malformed JSON |
| `integrations/immich.py` | Immich REST client |
| `util/fs.py` | `SafeFS` and atomic writes. **Every change to the organised tree goes through this** |
| `util/images.py` | Previews, sharpness, exposure, straighten, crop |
| `util/exif.py` | exiftool batches, date and time-zone parsing |
| `util/hashing.py`, `util/log.py` | sha256 and dHash; logging |

## `deploy/` and `scripts/`

| Path | Purpose |
|---|---|
| `deploy/install.sh` | Nine-step Ubuntu 24.04 installer. **Enables the nightly timer and a USB trigger**; see 05 |
| `deploy/lumen/setup-lumen.sh` | Clones and sets up LUMEN at the pinned commit |
| `deploy/models/download.sh`, `models.lock` | Builds llama.cpp, downloads models, records checksums |
| `deploy/immich/` | Compose file and example environment |
| `deploy/systemd/` | Services, timer, udev rule, and a README on policy setup |
| `scripts/bench_models.py` | Model speed and agreement benchmark; also `afterglow bench` |
| `scripts/count_library.sh` | Counts files by extension, read-only |

## `tests/`

Files map one to one onto modules (`test_stage_cull.py` tests `stages/cull.py`). Special ones:

| File | Role |
|---|---|
| `conftest.py` | Synthetic images, `FakeState`, `FakeFS`, `fake_ctx`, `add_file` |
| `fake_lumen_mcp.py` | Fake LUMEN subprocess |
| `test_recovery.py` | Real database and pipeline: reruns, interruption, undo. **Extend this when you touch run or undo behaviour** |

Most stage tests use `FakeState`, not SQLite. A change to `state.py` can pass stage tests and still break a real run.

## Where to make common changes

| Change | Files |
|---|---|
| New config key | `ARCHITECTURE.md` §2, `afterglow/config.py`, `config/afterglow.example.toml`, `tests/test_config.py` |
| New stage | `ARCHITECTURE.md` §5, `stages/base.py` (`STAGE_ORDER`), `pipeline.py` (`load_stages`), new module, labels in `dashboard.py` |
| Table change | `ARCHITECTURE.md` §3, `state.py`. There is no migration code yet; see 06 |
| New LUMEN call | `integrations/lumen.py`, `tests/fake_lumen_mcp.py`, `ARCHITECTURE.md` §6 |
