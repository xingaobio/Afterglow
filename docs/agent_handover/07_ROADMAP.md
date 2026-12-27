# Roadmap

The plan comes from the project review of 2026-12-27. The owner agreed to start fixing in that order; items marked
*proposed* have not been confirmed individually. `plan.toml` holds the short version shown on the dashboard.

## Phases and gates

Do not start a phase before the previous gate passes. Work that needs no real photos can run in parallel.

| Phase | Work | Gate | State |
|---|---|---|---|
| 1 | Duplicate report on 20 to 50 copied RAWs with their edits | The owner checks every row and finds no copy worth keeping marked `redundant` | **Blocked**: needs photos |
| 2 | Fix ten blockers, add a run lock and CI | Tests and CI pass | Done, PR #3 |
| 3 | Trial on a few hundred copied photos on the Ubuntu machine | Source checksums unchanged, every failure explained, time per photo recorded, undo works | **Blocked**: needs photos and the machine |
| 4 | Fix photo-quality problems (Q1 to Q11) *proposed* | The owner samples about 100 photos and accepts the result | Open |
| 5 | Classifier, protection rules, action tags *proposed* | Wrong rejections on **unseen** photos are acceptable to the owner | Open |
| 6 | The full library, one folder batch at a time | An independent backup is confirmed first | Blocked by 1 to 5 |

**Until phase 3 passes: no new features and no connection to the original library.** Bug fixes in phase 4 are allowed
earlier, because synthetic tests can prove them.

## Priorities

| Priority | Item | Depends on |
|---|---|---|
| P0 | Duplicate report trial | Photos from the owner |
| P0 | Pipeline trial on copies | Photos, machine, installer working |
| P1 | Q8: survivor of a deleted duplicate stays rejected | Nothing. Must land before any cleanup |
| P1 | Q1: HEIC support | Nothing. Must land before phone photos are tried |
| P1 | Q6: time zones | Decision on the zone for cameras without an offset |
| P1 | Q2, Q4, Q5: burst, HDR and batch detection | Nothing |
| P2 | Q7, Q10, Q11: re-processing, EXIF, export collisions | Nothing |
| P2 | Q3, Q9: publish merged images, smarter crops | Q2 first, or wrong merges get published |
| P2 | R2, R7: visible failures, retry under the lock | Nothing |
| P2 | Correct the contradictions listed in 03 | Nothing |
| P3 | Classifier integration, protection rules, action tags | Phase 3, classifier results |
| P3 | Dependency lock file, database migration code | Before real data accumulates |

Details and acceptance criteria: [`NEXT_ACTIONS.md`](../../NEXT_ACTIONS.md).

## Planned features, as far as they are defined

- **Classifier**: use the owner's keep/reject model in `cull`. Integration is not designed. Start by writing it into
  `ARCHITECTURE.md`. Show scores before letting them reject anything.
- **Protection rules**: folders for commercial projects and composite sequences must skip culling. The rule format is
  not designed.
- **Immich action tags**: the owner tags photos in Immich and Afterglow acts on them. Agreed names: `修复` (repair),
  `超分` (super-resolution), `调色-风格名` (grade with a named style), `不处理` (leave alone), `不要淘汰` (never reject).

## Open questions

For the owner:

1. When can the two sets of test copies be provided, and do they include HEIC and edited RAWs?
2. Has anything been installed or run on the Ubuntu machine already?
3. What did the classifier's training report say?
4. Which time zone should apply to camera photos without an offset?
5. Is a local dashboard enough?

For testing on the machine:

1. Do the vision model and LUMEN fit in 8 GB together (R3)?
2. Do the Immich endpoints match the installed version (R5)?
3. Does Immich index symlinked files? Rejected photos depend on this only for display.
4. How long does one photo really take?
