# A36: bounded memory for `products.flow_frame` on large flow sidecars

## Finding

Lane B traced this to `services/flood_engine/products.py`. `_load_flow` is wrapped in `@lru_cache(maxsize=2)`, and it decompressed and kept whole flow sidecars: u, v and wse are about 2.1 GB per 30 m 72 h run.

Lane B's service (937a079) no longer calls it. Any other caller still paid it: CLI, notebooks and tests.

## Change

- **Small sidecars:** up to `FLOW_CACHE_MAX_BYTES` = 256 MB of decompressed u+v+wse (120 m, 60 m and focus runs, short runs). They keep the existing whole-array `_load_flow` cache, so behaviour and speed are unchanged.
- **Large sidecars:** `_read_flow_frame` streams only the requested frame from each npz member. It reads the npy header, then inflates up to frame k in 8 MB chunks, and keeps nothing between calls.
- **File handles:** none are held open between calls, so run-retention deletes on Windows are not blocked.
- **Outputs:** values are byte-identical (`tests/flood_engine/test_a36_flow_frames.py`):
  - a synthetic sidecar with a wse offset, every frame;
  - a real engine run through `flow_frame`, `velocity_frame` and `wse_frame` at strides 1 and 2, with the streaming path forced;
  - Lane B's `test_v3_a25_adapter.py` passes unchanged (15/15).

## Evidence

Script: `a36_flow_memory.py`. Results: `A36_FLOW_MEMORY.json`.

Run: live run `sim-20261124T124612Z-ea6d775a` (30 m, 145 frames, 2,097,744,384 bytes of u+v+wse decompressed). Each variant ran in its own subprocess, with `flow_frame` at stride 1 for the first, middle and last frames, then the last again. The bodies are identical (sha256).

| Path | Peak private increase | Retained after | Request times (s) |
|---|---:|---:|---|
| Whole-array cache (pre-A36) | +2,406 MB | +2,293 MB | 4.45, 0.50, 0.54, 0.48 |
| Per-frame streaming (A36) | +407 MB | +285 MB | 0.56, 5.0, 8.7, 8.8 |

The memory left after streaming is mostly the JSON body of one full-resolution 30 m frame.

## Trade-off

On large sidecars, a late frame costs up to about 9 s, because deflate has to be inflated from the start of each member. A forward cursor would make playback cheap, but it needs open file handles, which block deletes on Windows. Fast per-frame access is the service's job: it uses the B63 per-frame planes.
