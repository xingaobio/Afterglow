# CLAUDE.md

Afterglow is a local, unattended, undoable pipeline that organises one person's photo library (about 1 TB of RAW, JPEG,
phone photos and video) on Ubuntu 24.04. Python 3.12 CLI, SQLite state, with LUMEN RAW, a local vision model and Immich
as external services.

**New here? Read [`docs/agent_handover/00_START_HERE.md`](docs/agent_handover/00_START_HERE.md), then
[`CURRENT_STATE.md`](CURRENT_STATE.md) and [`NEXT_ACTIONS.md`](NEXT_ACTIONS.md).**

## Hard rules

1. **Originals are read-only.** Never write to, move or delete anything under `paths.source`. Trials use copies.
2. **Everything is undoable.** File changes go through `ctx.fs` (`SafeFS`); Immich writes call `ctx.undo.record` first.
3. **Everything is resumable.** Per-file status lives in the `steps` table.
4. **No automatic deletion.** `afterglow dedup` only reports.
5. **This repository is public.** Never commit photos, databases, label exports, keys or private paths.

## Architecture

`cli.py` → `pipeline.py` → ten stages in the order of `STAGE_ORDER` (`afterglow/stages/base.py`): backup, index, cull,
group, understand, process, merge, video, publish, people. State is in `<work>/afterglow.db`.

| Path | What |
|---|---|
| `ARCHITECTURE.md` | **The contract** (Chinese). Change it before the code |
| `afterglow/stages/` | One file per stage |
| `afterglow/state.py` | Schema and all SQL |
| `afterglow/util/fs.py`, `afterglow/undo.py` | Safe writes and undo |
| `afterglow/integrations/` | LUMEN, vision model, Immich |
| `afterglow/dedup.py`, `afterglow/dashboard.py` | Standalone report and status page |
| `deploy/` | Installer, services, model pins |
| `plan.toml` | Plan shown on the dashboard; keep it current |

## Commands

```bash
python3.12 -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]'
ruff check .
pytest -q                                   # no GPU, network or exiftool needed
afterglow --config FILE run --dry-run       # plan only, writes nothing
afterglow doctor
```

Both checks must pass before a pull request; CI runs them too.

## Conventions

- Line length 120, type hints, dataclasses, `pathlib`. No `shell=True`. No swallowed exceptions.
- User-facing text is Chinese. Answer the owner in the language they write in.
- Each bug fix gets a regression test. Use `tests/test_recovery.py` for run and undo behaviour, because most stage tests
  use a fake state.
- One subject per pull request. The owner decides on merges.
- When work finishes, update `plan.toml`, `CURRENT_STATE.md` and `NEXT_ACTIONS.md`.

## Priorities and risks

- Next: a duplicate-report trial, then a pipeline trial, both on **copied** photos. Both wait for the owner.
- No new features and no connection to the original library before the trial passes.
- Nothing has run against real photos, LUMEN, the vision model, Immich or a GPU. Passing tests do not change that.
- Known bugs include unreadable HEIC, bursts merged as focus stacks, and mixed time zones:
  [`03_DEVELOPMENT_STATUS.md`](docs/agent_handover/03_DEVELOPMENT_STATUS.md).
- `deploy/install.sh` turns on nightly and USB-triggered runs. Turn both off before a trial:
  [`05_ENVIRONMENT.md`](docs/agent_handover/05_ENVIRONMENT.md).

## Handover documents

[Start](docs/agent_handover/00_START_HERE.md) ·
[Architecture](docs/agent_handover/01_ARCHITECTURE.md) ·
[Code map](docs/agent_handover/02_CODEBASE_MAP.md) ·
[Status](docs/agent_handover/03_DEVELOPMENT_STATUS.md) ·
[Decisions](docs/agent_handover/04_TECHNICAL_DECISIONS.md) ·
[Environment](docs/agent_handover/05_ENVIRONMENT.md) ·
[Data and validation](docs/agent_handover/06_DATA_AND_VALIDATION.md) ·
[Roadmap](docs/agent_handover/07_ROADMAP.md) ·
[Agent context](docs/agent_handover/08_AGENT_CONTEXT.md)
