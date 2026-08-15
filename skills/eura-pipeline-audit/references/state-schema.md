# State manifest schema

One file, `audit_state.json`, in the Drive folder `Eura Coaching Audit`. Overwritten each run.

It exists because two people run this skill from two machines and the selection rule depends on history. Without it, both founders would keep sampling the same interesting-looking photos and the coverage numbers would be fiction.

---

## Structure

```json
{
  "version": 1,
  "created": "2026-08-12",
  "last_run": "2026-08-12",
  "run_count": 1,
  "male_rotation_index": 1,
  "female_rotation_index": 0,
  "photos": {
    "mens_casual_office_look_18.jpg": {
      "category": "mens_casual",
      "usage_count": 1,
      "last_used": "2026-08-12",
      "history": [
        {
          "date": "2026-08-12",
          "scenarios": ["M1", "H2"],
          "personas": ["test_audit_jordan", "test_audit_miles"],
          "red_flags": 1
        }
      ]
    }
  },
  "runs": [
    {
      "date": "2026-08-12",
      "report_filename": "audit_2026-08-12.html",
      "gender": "male",
      "photo_count": 10,
      "personas": ["test_audit_jordan", "test_audit_miles"],
      "total_cells": 40,
      "red_flag_count": 6,
      "operator": "marcus"
    }
  ]
}
```

---

## Field notes

**`male_rotation_index` / `female_rotation_index`** — which pair runs next on each side. Male cycles `0: Jordan+Miles`, `1: Miles+Cal`, `2: Jordan+Cal`; female cycles `0: Elena+Priya`, `1: Priya+Sam`, `2: Elena+Sam`. A manual persona override should still increment the relevant gender's index, so the rotation does not stall on repeated overrides.

**One run is one gender (Option A).** The selector picks a gender, filters the photo pool to it, and seeds only that gender's next pair — so only that gender's index moves. Advancing both would silently skip a pairing on the side that did not run. `build_report.py` owns the increment (it is the only script that writes the manifest; the selector reads state and writes `batch.json`), and it reads the run's gender off `run.json`.

**Migration from the single-index shape.** Manifests written before gender routing carry one `persona_rotation_index`. Both scripts migrate it transparently on read: the old value seeds `male_rotation_index` (all three original personas were male), `female_rotation_index` starts at 0, and the old key is dropped on the next write. No operator action, and the field is gone after one run. A reset was rejected deliberately — it would throw away `run_count`, the `photos` map, and every per-photo history entry, which is the whole reason the manifest exists.

**`photos`** — keyed by exact filename. `category` is parsed from the filename prefix, not stored by hand, so a photo added to Drive later needs no manual registration. A photo present in Drive but absent from this map is treated as `usage_count: 0` and is preferentially selected — which is the behavior you want when new photos land.

**`history`** — per-photo run log. `red_flags` is the count of red differentiation flags that photo produced in that run. This is the field that answers "which photos keep breaking the pipeline," which over a few weeks is more valuable than the coverage numbers.

**`runs`** — the run log. `operator` is whoever triggered it; ask the user if it is ambiguous, since the point of recording it is to explain gaps in the sequence later. `gender` records which side ran, and it is also the field the selector reads to alternate: the next run takes the opposite gender of the last entry here. It lives on the run log rather than as a top-level `last_gender` so there is exactly one record of what ran last and it cannot disagree with itself.

---

## First-run initialization

When `read_from_drive` returns `found: false`, initialize:

```json
{
  "version": 1,
  "created": "<today>",
  "last_run": null,
  "run_count": 0,
  "male_rotation_index": 0,
  "female_rotation_index": 0,
  "photos": {},
  "runs": []
}
```

An empty `photos` map is correct — every photo in Drive is then unused and the first selection is purely stratified by category. Do not pre-populate it from the Drive listing; letting it fill in as photos are actually used keeps "never tested" meaningful.

---

## Concurrency

Last write wins. There is no locking, and adding one would be over-engineering for two people who are not going to run this simultaneously by accident.

The realistic failure is both founders running on the same morning: the second run reads state from before the first finished, selects an overlapping batch, and overwrites the first run's manifest update. The reports both survive (they are date-stamped and the second would need a `_2` suffix), but one run's usage counts are lost.

If the user mentions the other founder is mid-run, wait or coordinate rather than racing. If it happens anyway, the damage is one run's worth of usage counts — annoying, not corrupting, and self-correcting within a few runs since the affected photos just get re-selected sooner than they should have.
