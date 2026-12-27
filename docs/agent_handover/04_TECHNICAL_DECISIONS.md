# Technical decisions

"Owner" marks a choice the owner stated. "Agent" marks one made by an earlier agent; those are easier to revisit.
Conversations behind these are not in the repository, so this file is the record.

## Product decisions

| Decision | By | Why | Consequence |
|---|---|---|---|
| Fully automatic, no manual review step | Owner | About 1 TB is too much to review by hand | Undo and safe defaults matter more than features |
| Originals are never modified | Owner | Irreplaceable | Rule 1; XMP goes to `output/xmp/`, never beside the photo |
| Copy picks to the SSD, link the rest | Owner | Picks stay usable without the external drive | `copy_picks` default; needs much more disk space |
| Immich on this computer only | Owner | Privacy | Ports bind to 127.0.0.1 |
| 4B vision model only | Owner | 8 GB of VRAM; the 35B model was optional, for event names | `brain_server` is empty by default |
| Person albums, natural-language batch grading, run reports | Owner | Chosen from a list of extras | Stage `people`, `[grade]`, `report.py` |
| Automatic phone import | Owner did not choose it when offered | | Do not add it unprompted |
| Dedup v1: find duplicate RAWs, protect edited versions and their files, report space. Test photos first, never delete, do not connect the original library | Owner | Safety | `dedup.py` refuses `paths.source` and has no delete function |
| Dashboard is a local page, not hosted | Agent | The library is private | The owner has not confirmed this |

## Architecture decisions

| Decision | Why | Rejected alternative |
|---|---|---|
| LUMEN RAW as a black box through its CLI and MCP mode | Upstream can be updated; clean licence boundary | Copying its algorithms into this project. Kept as second choice |
| `LumenLib` direct import for denoise, super-resolution, merge | LUMEN's CLI does not expose them | None available |
| Straighten and crop done by Afterglow | LUMEN's `edit.apply` does not support geometry | |
| Grading adds small model-proposed changes to current slider values, then sends final values | `edit.apply` takes **final values, not increments**. Sending increments would erase auto tone | An earlier version did that; corrected in review |
| A fixed pipeline calls the model for narrow jobs | Predictable and resumable | A local model driving LUMEN photo by photo: judged slow and unstable |
| Qwen3-VL-4B | Fits the 8 GB card with room for other work | Gemma 4 12B: judged too tight on 8 GB |
| SQLite, all SQL in one file | One user, one machine; easy to audit | |
| Contract first | Several agents wrote modules in parallel against one interface | |
| Dry run plans on an in-memory database copy | The first version wrote files during a dry run | |
| A run lock that fails at once | Timer, USB trigger and manual runs can collide | Waiting, which could queue runs for days |
| Undone items stay undone until `redo` | Otherwise the next nightly run would put them back | |
| Duplicates mean byte-identical RAWs only | No false positives; wrong advice could cost a photo | Perceptual similarity: out of scope for v1 |
| Any file sharing a RAW's stem is protected, whatever its type | Unknown sidecars may hold edits | A list of known extensions; it missed real cases |

## Keep/reject judgement

- In an early test on ten photos the owner would reject, the 4B model kept eight. A 27B model took about 40 s per photo.
  These figures come from conversation notes and cannot be reproduced from this repository.
- This led to a small classifier trained on the owner's own labels, with a slim form (keep, reject, review, optional
  reason) instead of professional-style annotation.
- The model prompt therefore should not be trusted for culling. Today culling uses sharpness, exposure, faces and bursts.

## Constraints

- Target: Ubuntu 24.04, Python 3.12, RTX 2000 with 8 GB VRAM, 32 GB RAM, 256 GB system SSD plus a 1 TB SSD.
- Tests must pass with no GPU, no exiftool and no network (`CONTRIBUTING.md`).
- User-facing text is Chinese.

## Unresolved

| Question | Who decides |
|---|---|
| Is the local dashboard the right form? | Owner |
| How many wrongly rejected photos are acceptable? | Owner, after seeing classifier results on new photos |
| Does darktable's MCP server read an existing XMP when given a path? | Test. `darktable-cli` takes an explicit XMP and may suit previews better |
| Where should the classifier live: this repository or its own? | Owner |
