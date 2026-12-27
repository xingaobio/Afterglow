# Agent context

What you would otherwise have to ask, or learn by breaking something.

## The owner

- Works alone and usually writes in Chinese. Answer in the language they use. Repository user docs are Chinese.
- Wants results without manual review steps, but is strict about photo safety.
- Does photography work: RAW and JPEG, camera and phone, with darktable in the workflow. Commercial projects and composite
  sequences are in the library and must not be culled.
- Merges pull requests, or asks for the merge. Do not merge on your own.

## Working agreement

1. **Contract first.** Change `ARCHITECTURE.md`, then code and tests, in one pull request.
2. **One subject per pull request**, with what was and was not tested stated plainly.
3. **Update as you go**: `plan.toml`, `CURRENT_STATE.md` and `NEXT_ACTIONS.md` when a task finishes or the plan changes.
4. **Every bug fix gets a regression test** that fails on the old code.

## Code conventions

- Python 3.12, type hints, dataclasses, `pathlib`. Line length 120.
- SQL only in `afterglow/state.py`.
- Changes under `organized/` and to XMP go through `ctx.fs` (`SafeFS`). Immich writes call `ctx.undo.record` first.
- Subprocesses: argument list, `check=False`, a timeout, never `shell=True`.
- Never swallow an exception: log it, or return `StepOutcome.failed`.
- Messages to the user are Chinese; do not mix languages inside one message.
- Shell scripts: idempotent, `set -euo pipefail`, and cite the official source for any external URL or flag.

## Traps

| Trap | Detail |
|---|---|
| Green tests are weak evidence | Stage tests use a fake state, fake LUMEN and fake Immich |
| `FakeState` can drift from `State` | When you add a method to one, add it to the other and cover it in `test_state.py` or `test_recovery.py` |
| LUMEN slider values are final, not increments | Read the current value, add, then send |
| LUMEN edits are lost if its process restarts | Keep the whole chain inside `lumen.sequence()` |
| Changing `paths.work` leaves the GPU lock and LUMEN database behind | See [05](05_ENVIRONMENT.md#configuration) |
| Undone files do not come back | By design. `afterglow redo --stage publish` releases them |
| Photos not appearing in the library | Their event may have no name yet because the model server was down |
| `status` shows 0 for `backup` and `people` | They keep no per-file steps |
| Exit code 2 looks like success in systemd | Read the report or the dashboard |
| `plan.toml` links to a review document | It is private to the owner. Its findings are carried over into 03 and 07 |
| `dedup` rejects the configured source | Intended. Copy test files elsewhere; do not weaken the check |

## Assumptions carried by the design

None of these has been tested:

- The camera writes usable EXIF: time, exposure bias, sometimes focus distance.
- 200 files per batch suit the machine's memory.
- The 4B model returns valid JSON often enough. One malformed reply is retried.
- The output disk has room for copied picks. The README's own example is roughly 300 GB if 30% are picks.

## Privacy

The repository is public. Do not commit photos, EXIF dumps with locations, label exports, databases, reports with real
file names, API keys, or the owner's private paths. Test with generated images.

## Sources behind this package

Code, Git history, pull requests and CI on GitHub; the project's saved notes; the review document of 2026-12-27; and the
two design conversations of November 2026. Where a statement rests on conversation notes only, the text says so.
Conversations cannot be opened from the repository, so ask the owner when something is missing.
