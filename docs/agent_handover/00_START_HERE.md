# Start here

Handover package for `xingaobio/Afterglow`, audited on **2026-12-27** against `main` at `f8e8639`.
Everything here was checked against the code unless it says otherwise.

## What this project is

Afterglow is a Python command-line pipeline that organises one person's photo library (about 1 TB of RAW, JPEG,
phone photos and video) on their own Ubuntu machine. It backs up, indexes, culls, groups, tags, edits and publishes
the photos to a folder tree and a local Immich server. It runs unattended, so it must never damage an original and
everything it changes must be undoable.

## Where it stands

- **The software is written, but it has never processed a real photo library.** All ten stages, undo, reports, the
  RAW duplicate report and the dashboard are implemented. 306 tests and `ruff` pass.
- **All testing used synthetic photos and fake services.** LUMEN RAW, the vision model, Immich, exiftool on real camera
  files, systemd, udev and the GPU have never been exercised by this project, as far as any record shows.
- **It is not ready for the original library.** Known photo-quality bugs are open, and there has been no trial on copies.
- **The next step is blocked on the owner**: 20 to 50 copied RAW files for the duplicate report, then a trial on a few
  hundred copied photos on the Ubuntu machine.

## Status words used in this package

| Word | Meaning |
|---|---|
| IMPLEMENTED | The code exists and was read. It does **not** mean it works on real data |
| PARTIAL | Some of it exists; the gap is stated |
| PLANNED | No code in this repository |
| UNKNOWN | Could not be verified; who or what can settle it is stated |

## Reading order

1. [`CLAUDE.md`](../../CLAUDE.md): rules and commands.
2. This file.
3. [`CURRENT_STATE.md`](../../CURRENT_STATE.md) and [`NEXT_ACTIONS.md`](../../NEXT_ACTIONS.md): where to resume.
4. Then, as needed:

| File | Read it when |
|---|---|
| [01_ARCHITECTURE.md](01_ARCHITECTURE.md) | You need the design, stage contracts or data flow |
| [02_CODEBASE_MAP.md](02_CODEBASE_MAP.md) | You need to find code |
| [03_DEVELOPMENT_STATUS.md](03_DEVELOPMENT_STATUS.md) | You need what is done, open bugs, or documentation errors |
| [04_TECHNICAL_DECISIONS.md](04_TECHNICAL_DECISIONS.md) | You are about to change a design choice |
| [05_ENVIRONMENT.md](05_ENVIRONMENT.md) | You are installing, running or testing |
| [06_DATA_AND_VALIDATION.md](06_DATA_AND_VALIDATION.md) | You touch the database, or need what has been validated |
| [07_ROADMAP.md](07_ROADMAP.md) | You are planning work |
| [08_AGENT_CONTEXT.md](08_AGENT_CONTEXT.md) | You need the owner's preferences and the traps |

The repository's own [`ARCHITECTURE.md`](../../ARCHITECTURE.md) (Chinese) is the **contract**. This package describes
and indexes it; it does not replace it. If the two disagree about intended behaviour, `ARCHITECTURE.md` wins. The known
places where the contract itself disagrees with the code are listed in
[03_DEVELOPMENT_STATUS.md](03_DEVELOPMENT_STATUS.md#documentation-that-contradicts-the-code).

## First ten minutes

```bash
git fetch origin main && git log --oneline -5 origin/main   # has anything landed since f8e8639?
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
ruff check .
pytest -q          # 306 passed at the audit, about 35 s
```

Then ask the owner whether test photos are available. If they are, start at item 1 of `NEXT_ACTIONS.md`. If not, take
the first item there that is marked as not blocked.

## Never do these

1. Never write to, move or delete anything under `paths.source`, and do not point any command at the owner's original
   library. Trials use copies.
2. Never add automatic deletion. The duplicate report is a report only, by the owner's explicit limit.
3. Never say the pipeline is "verified" because the tests pass. Say what the tests covered.
4. Never commit photos, databases, API keys, label exports or machine-specific private paths. **This repository is public.**
