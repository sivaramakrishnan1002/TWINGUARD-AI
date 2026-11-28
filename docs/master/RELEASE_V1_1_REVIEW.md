# Release review — v1.1 (I29) — 2026-11-28

**Reviewer:** the Integrator (Lane I). **Scope:** everything committed after `v1.0` (d501438): 125 commits up to Lane A's 92c59b1, plus this review's commit. **Decision:** **RELEASE v1.1** as a local annotated tag on this review's commit. Sessions do not push. The coordinator pushes `main` and the tags, using the secret-scan result below.

## What v1.1 adds over v1.0

| Area | Tasks (commit) | Integrator verification |
|---|---|---|
| Citywide 30 m flood engine | A30 (f525c43), A31 (0e2e241), A32 (57e6151) | The A31 deepest-cell check returned GO. The `citywide_30m_v2` pit fill and the per-grid display masks are documented. |
| 30 m live mode (CR-022) | B59 (ba09bc8), B61 (4f5d533), B62 (70f5930), B63 (3347f73), B65 (965448f) | Measured 72 h 30 m v2 run: 707.5 s cycle, mass balance 2e-6, 294 MB VRAM. The serving caches are byte-identical after compression. |
| Forecast spread and members (CR-023) | B66 (7de9f4f), B67 (b06676a), B68 (80a068a) | Cycle 744 s against the 1,800 s budget. Members are labelled and never the headline run. |
| Mapbox 3D twin (OD-2026-11-14) | I28 (40c601c), B60 (cee0441), B64 (9ce1447) | Open Buildings heights and 3D water. Attribution is visible. Tokens are only in git-ignored local files. |
| 9-tab UI (OD-2026-11-18) | B72 (6d4430b, a3dcf42), B74 (eef203c), B76 (a80e947) | e2e 104/104 on RTX 3050 and Iris Xe; 0 console errors on all 9 tabs; the 3D twin only on tabs 1, 3 and 9. The run pickers equal the /v3 catalogue. |
| Performance and memory (OD-2026-11-17d) | B70 (8208cd8), B71 (e07bf39), A35 (f4946b0), A36 (6937f2d) | JS heap peak 428 / 432 MB; FPS above 140. I29 re-sample (f43e117): the service is flat at 106 MB private through a 30 m cycle and 636 MB after the UI's first requests; the worker peaks at 2,627 MB. A36 `flow_frame` +2.4 → +0.4 GB, with byte-identical bodies. |
| Run catalogue and store (OD-2026-11-20, OD-2026-11-24) | B75 (4a93d65), B77 (d482d45, df55b18, d1ca205) | Canonical 2015 / 2021 / 2023 replays. The archive moved 32 runs (781 MB) and deleted nothing; a restore script exists. |
| Documentation | A33 (703f5f8), A34 (d34b9c5, 92c59b1), B69 (8a72482), B73 (2587128, d7d3992) | Report, paper and handbook are updated for the 9 tabs and v1.1 performance. The links resolve and the diffs contain no tokens. |

C4 v3 contract: `docs/api/ai-service.yaml` has 45 paths and 47 operations; 32 of the paths (34 operations) are `/v3`. All v3 operations are mounted and promoted.

## Protocol checks (2026-11-28, this session, on 92c59b1 plus STATE)

| Check | Command | Result |
|---|---|---|
| State integrity | `tools/master/verify_state.py` | exit 0, no drift |
| Gates | `tools/master/gate_check.py G0`…`G6` | G0–G6 all READY |
| Requirements | `python -m pip check` | "No broken requirements found." |
| Migration numbering | `database/migrations/` | unique: 001–014, 100, 101. None applied by this review. |
| API contracts | `tools/validate_api_contracts.py` | PASS. AI service: 45 paths, 47 operations. Backend: 11 paths, 12 operations. |
| Backend suite | `mvn -o -B -ntp -q -f services/backend/pom.xml test` | exit 0; 30 tests, 0 failures, 0 errors |
| Full Python suite | `python -m pytest -q --import-mode=importlib -p no:cacheprovider` | **565 passed, 1 skipped** (env-gated isolated PostgreSQL test), 145 subtests passed, 590.7 s |
| UI unit tests | `node --test $(find tests/ui -name "*.test.mjs")` | 54 / 54 |
| Raw audit | `tools/audit_raw_logs.py` | `DATA_FILES=157; DATA_BYTES=30544672450; HASH_MATCH=157; NO_COMPARABLE_HASH=0; MISMATCH=0` |
| Final e2e | UI session, 27 Nov (`docs/ui/B72_NINE_TABS.md`) | 104 / 104 on RTX 3050 and Iris Xe |
| Live service memory | Lane B, `docs/trackb/B71_CYCLE_i29_937a079.json` | PASS: the service stays flat |

## Full-history secret scan (public remote `twinguard-ai-demo`)

Run over **all refs, 358 commits** (`git rev-list --all`). It was repeated on the tag commit before tagging (see Decision).

- **Token patterns: 0 hits.** Patterns: Google `AIza…` (35 characters), Mapbox `pk.eyJ…` and `sk.eyJ…`, Cesium ion and other HS256 JWTs (`eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.…`), GitHub `ghp_…`, and PEM private keys.
- **Env-variable assignments with values** (`VITE_GOOGLE_MAPS_API_KEY`, `VITE_MAPBOX_TOKEN`, `CESIUM_ION_TOKEN`, `VITE_CESIUM*`): 0 hits.
- **`.env*` files ever committed:** only `.env.example`. Its values are placeholders, for example `POSTGRES_PASSWORD=replace_with_a_local_secret`.
- **Ignore coverage:** `.env.local` and `frontend/.env.local` are ignored (`*.local`), as are `/data/raw/`, `/data/features/` (including `runs_archive/`) and `/backups/`. No files under `data/` are tracked.

## Limitations carried into v1.1

These are in addition to the v1.0 limitations in `GATE_G6_REPORT.md`, and are carried in report §11 and paper §7, item 6.

1. **On-battery Iris Xe measurement is still open** (B70 → B72). All performance figures were taken on mains power; the owner may take this measurement later.
2. **Overview "this frame" max on 30 m runs** is read from a 1-in-4 cell sample, so it is shown as a labelled lower bound. The run's peak comes from the full summary. A true per-frame max is **B78**, parked until after v1.1.
3. **Engine worker memory:** about 2.6 GB private at peak (A35: 2,635 MB; I29: 2,627 MB) against the 2 GB target. This is accepted by the coordinator. Most of it is the in-process torch/CUDA floor.
4. **A36 trade-off:** a late frame of a large 30 m flow sidecar takes about 9 s through the engine's JSON `flow_frame` path. The service itself uses the B63 per-frame planes.
5. **Caveated tasks kept as recorded:** B56, B59, B60, B61, B70, B72 and B74 are `done_with_caveats`. Their notes are in STATE.
6. **Warm reads of compacted run 8b50c455** slowed from 23.1 s to 37.3 s (B75 compaction). This is recorded, and nothing depends on it.
7. **Run archive:** `data/features/v3/runs_archive/` (781 MB) stays on disk. Deleting it is only ever the owner's manual call (OD-2026-11-24).

## Not part of v1.1

- **B78:** true full-resolution per-frame max depth and wet area. Parked, contract-first, after v1.1.
- **M8:** mentor dates, handled outside the project (OD-2026-11-17c).
- No database dump was needed: no v1.1 work wrote to the shared `twinguard` database. No Docker volume was touched.

## Decision

**v1.1 is released** as a local annotated tag on the commit that adds this review. The tag hash is reported to the coordinator. The coordinator pushes `main` and the tags; no session pushes.
