# Current state

**Updated 2026-12-27**, code at `f8e8639`. Update this file whenever work lands.

## In one paragraph

The pipeline, undo, duplicate report and dashboard are all written and merged. Tests and CI pass. Nothing has been run on
real photos or real services. The project is waiting for the owner to provide copied test photos.

## Active work

None. No open pull requests other than the one that adds these handover documents, no half-finished branches known.

## Recent changes

All merged on 2026-12-27:

- **PR #1**: `afterglow dedup`, a read-only report of byte-identical RAWs.
- **PR #2**: `afterglow dashboard` and `plan.toml`.
- **PR #3**: ten fixes. Output folders may not overlap the source; dry run writes nothing; an empty source is not a
  backup; undo restores overwritten XMP and stays undone; failed steps retry by themselves; `--only` works on the first
  run; re-exports replace the published copy; corrupt photos are not published. Also `redo`, a run lock and CI.

## Verified on 2026-12-27

| Check | Result |
|---|---|
| `pytest -q`, Python 3.12.3 | 306 passed |
| `ruff check .` | Passed |
| CI on `f8e8639` | Passed |
| Shell syntax of the deployment scripts | Passed |
| CLI help, dry run, doctor, dedup, dashboard on synthetic files | Behaved as documented |

Not verified: real RAW or HEIC files, exiftool output from real cameras, LUMEN, the vision model, Immich, the installer,
systemd, udev, GPU memory and speed.

## Immediate blockers

| Blocker | Needed from | Blocks |
|---|---|---|
| 20 to 50 copied RAW files, with their edits and exports | Owner | Duplicate-report trial |
| A few hundred copied photos and access to the Ubuntu machine | Owner | Pipeline trial |

## Most important known bugs

- HEIC photos cannot be read after a normal install.
- Ordinary bursts can be merged as focus stacks.
- If the original of a duplicate pair is deleted, the remaining copy stays rejected.
- Phone and camera times can disagree by the time-zone offset.

Full list with evidence: [`docs/agent_handover/03_DEVELOPMENT_STATUS.md`](docs/agent_handover/03_DEVELOPMENT_STATUS.md).

## Resume here

Open [`NEXT_ACTIONS.md`](NEXT_ACTIONS.md). If the owner has provided photos, start at A1. If not, start at B1.
