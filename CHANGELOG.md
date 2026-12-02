# Changelog

## 1.0.0 — 2026-12-02

The plumbing every module shared by copying, in one place.

- `people`: five copies that had drifted (notebook 314 lines, stocks 189, map and booking
  173 each) merged into one. The notebook's is canonical, with `public_url` (stocks),
  `chair_groups`, `everyone`, `in_demo` (map), `labs()` carrying `chair_group_id`, and
  `Person.admin_lab_ids` (map, booking) folded in.
- One clash renamed rather than guessed at: the map's and booking's `memberships(username)`
  is `membership_labs(username)` here, because the notebook's `memberships()` means
  everyone's labs. A module moving over changes its call sites to whichever it meant.
- `viewer`: three byte-identical copies, now one. Where the converted PDF is kept is a
  seam — `as_pdf(..., cache=viewer.sqlite_cache(db.connect))` — so it imports no module's
  database.
- Verified against the Lab Notebook's own 122 tests with its `app/people.py` replaced by
  this package.
