# trellis-common

The plumbing every [Trellis Tools](https://github.com/Gardiner-Lab/Trellis-Tools) module
shares, in one place instead of one copy each.

```bash
pip install "trellis-common @ git+https://github.com/Gardiner-Lab/trellis-common@v1.0.0"
```

| module | what it is |
|---|---|
| `people` | who is signed in (the proxy's `X-Suite-User`), their labs, who leads one, who is a lab admin, chair groups, who has left, and the name they go by |
| `viewer` | showing a Word, PowerPoint or Excel file in the browser as a PDF through the suite's converter |

## Why

`people.py` was five copies that had **drifted** — 314 lines in the notebook, 189 in
stocks, 173 each in the map and booking. That file decides who may see whose work, so
five dialects of it is five answers to one question. `viewer.py` was three byte-identical
copies.

The notebook's `people` is canonical here, with what only the others had folded in
(`public_url`, `chair_groups`, `everyone`, `in_demo`, and `labs()` carrying
`chair_group_id`). One clash is renamed rather than guessed at:

| was | here | means |
|---|---|---|
| `memberships()` (notebook) | `memberships()` | every person's labs |
| `memberships(username)` (map, booking) | `membership_labs(username)` | one person's labs |

A module moving to this package changes its call sites to whichever it meant.

`viewer` no longer imports a module's database. Where the converted PDF is kept is a seam:

```python
from trellis_common import viewer
pdf = viewer.as_pdf(sha, name, mime, data, cache=viewer.sqlite_cache(db.connect))
```

## Versioning

Each module pins a tag. **Tag this before the tools that pin it**, as tool images are
published before the suite tag that pins them. This package never depends on the suite or
on a tool, so the ordering stays one-way — which is also why it is not inside the suite
repository: a tool pinning a suite tag, while the suite pins tool versions, cannot be
released in either order.
