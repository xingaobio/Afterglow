# Architecture

The contract is [`ARCHITECTURE.md`](../../ARCHITECTURE.md). This is a condensed English view with pointers into the code.
Status: IMPLEMENTED throughout unless marked.

## Three rules the design exists to protect

| Rule | How the code enforces it |
|---|---|
| Originals are read-only | `SafeFS._guard_dst` in `afterglow/util/fs.py` raises `SourceProtectedError` for targets under the source. `Config.validate` in `afterglow/config.py` rejects work, output, organized or backup folders that overlap the source. The one exception is `organize.mode = "move"`, which is opt-in and gated on a recent verified backup |
| Everything is undoable | `SafeFS` and the Immich calls write `undo_log` before acting. `UndoLog.undo` in `afterglow/undo.py` replays it backwards. Files under `output/` are regenerable and are **not** covered by undo |
| Runs are resumable | One `steps` row per file and stage. Finished steps are not repeated; failed ones are retried by the next run |

## System view

```
 source drive (read-only)
        |
        v
 afterglow CLI -> pipeline.run -> run_lock -> stages in order
        |                                       |
        |              +------------------------+-----------------------+
        |              v                        v                       v
        |      LUMEN RAW subprocess      llama-server            local tools
        |      MCP over stdio            Qwen3-VL-4B, HTTP       exiftool, rsync, ffmpeg
        v
 SQLite  <work>/afterglow.db     (all state, undo log)
        |
        v
 output/ (exports, crops, enhanced, merged, xmp)  ->  organized/ tree  ->  Immich (local, REST)
                                                  \->  reports/ (HTML)
```

## Stages

Order is `STAGE_ORDER` in `afterglow/stages/base.py`. There are **ten** (older text says nine).

| # | Stage | Per file? | GPU lock | Requires | What it does |
|---|---|---|---|---|---|
| 1 | `backup` | no | no | none | `rsync` copy, never `--delete`, then verify. An empty source is an error |
| 2 | `index` | yes | no | none | Walk the source, sha256, dHash, EXIF, previews, RAW+JPEG pairing, exact duplicates |
| 3 | `cull` | yes | no | index | Sharpness, faces and bursts from LUMEN, or a Laplacian fallback; quality score; `pick` and `reject_reason` |
| 4 | `group` | no | no | cull | Events by time and GPS; HDR, focus, panorama and time-lapse sequences |
| 5 | `understand` | yes | yes | cull, group | Vision model writes caption, scene, tags and style; names events |
| 6 | `process` | yes | yes | understand | LUMEN auto tone, preset, model-proposed grade, export; then straighten, crop, optional AI enhance |
| 7 | `merge` | no | yes | understand | Merges HDR, focus and panorama groups, through LUMEN's library or an OpenCV fallback |
| 8 | `video` | yes | yes | understand | Probe, keyframes, 1080p proxy, time-lapse |
| 9 | `publish` | no | no | understand | XMP files, organised tree, Immich library, albums, tags, descriptions |
| 10 | `people` | no | no | publish | Person albums from Immich face recognition |

Details worth knowing:

- `understand` is a *soft* prerequisite: if the model server is down, later stages can still run with default styles.
  Photos exported meanwhile keep the default look until `afterglow redo --stage process`.
- `publish` skips photos whose event has no name yet, so folders are not renamed later (`ARCHITECTURE.md` §11.4).
- `backup` and `people` keep no per-file steps, so `status` shows zeros for them.

### Quality score

`quality_score` in `afterglow/stages/cull.py`: 0.6 × sharpness + 25 × exposure + a 15-point face term.

### Sequence detection thresholds

Constants at the top of `afterglow/stages/group.py`:

| Kind | Rule |
|---|---|
| HDR | gaps ≤ 3 s, 3 to 9 frames, span ≥ 2 EV |
| Focus | gaps ≤ 5 s, ≥ 4 frames; focus distance monotone, or dHash distance ≤ 6 when distance is missing |
| Panorama | gaps ≤ 10 s, 3 to 20 frames, same exposure, dHash distance 12 to 30 |
| Time-lapse | ≥ 60 frames (configurable), interval variation < 0.2 |

## Control flow of one run

`afterglow/pipeline.py`:

1. `run()` takes `<work>/run.lock`. A second process is refused at once (`RunLockedError`, exit code 2).
2. `_reset_steps()` sets failed steps in scope back to pending. `redo` also resets done steps and releases undone files.
3. Each stage runs in batches (`run.batch_size`, default 200) or once if global. GPU stages hold `GpuLock`, which also
   pauses Immich's machine-learning jobs.
4. One bad file marks only its own step failed. 20 consecutive batch exceptions abort a stage. If `index` aborts, for
   example because the drive is unplugged, no later stage runs.
5. The `runs` row is closed, then `report.finish_run` writes the HTML report, refreshes the dashboard and notifies.

A dry run takes a different path (`_plan`): it discovers files on an in-memory copy of the database, counts work and
writes nothing. Its counts for global stages are upper bounds.

## Undo model

- `afterglow undo --last | --run ID | --all`, each with `--dry-run`.
- Overwritten files are stashed in `<work>/undo/<run_id>/` first, so undo restores the previous version.
- An undone file is *held* (`kv` keys `undone_file:<id>`, `undone_person:<id>`) so the next run does not put it back.
  `afterglow redo --stage publish` releases it.
- A published edit that the owner changed by hand is detected by signature and never overwritten.

## Integrations

| Service | Client | Protocol | Verified against the real service? |
|---|---|---|---|
| LUMEN RAW | `LumenCLI`, `LumenLib` in `afterglow/integrations/lumen.py` | One JSON-RPC message per line over stdio, MCP `2025-06-18`; `LumenLib` imports LUMEN's Python modules | No |
| Vision model | `LLMClient` in `afterglow/integrations/llm.py` | OpenAI-compatible HTTP, default `127.0.0.1:8080` | No |
| Immich | `ImmichClient` in `afterglow/integrations/immich.py` | REST with `x-api-key`; tries both old jobs and newer queue endpoints | No. Two people endpoints carry an UNVERIFIED comment |

LUMEN edits live in the subprocess memory. The chain open → auto → preset → grade → export therefore runs inside
`lumen.sequence()`, which stops the client from restarting the process midway.

## Standalone tools

- **`afterglow dedup FOLDER`** (`afterglow/dedup.py`, contract §12): read-only report of byte-identical RAWs. Needs no
  database and no config. Refuses folders that overlap `paths.source`, and has no delete function.
- **`afterglow dashboard [--serve]`** (`afterglow/dashboard.py`, contract §13): status, analysis and the plan from
  `plan.toml`. Binds to 127.0.0.1 only, has no action buttons.
- **`afterglow watch`** (`afterglow/watch.py`): polls the source, runs on change or every 24 h.

## Trust boundary

Everything is local by design. Services bind to 127.0.0.1 and Immich mounts photo folders read-only. Outbound traffic is
limited to installation downloads and the optional report e-mail (`[report]`, off by default).
