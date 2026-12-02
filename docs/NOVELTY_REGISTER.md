# TwinGuard AI — Novelty register

**Owner:** the Integrator (I32), under OD-2026-12-02b. **Status of this file:** skeleton, 2026-12-02. Claims and evidence are filled in from verified work. The prior-art comparison (a literature and web check with citations) is in progress, and every "Prior art" entry marked *pending* will be completed before gate G9.

**Rules:**
- Each claim states what it is, why it is new, the prior art it is compared with, its evidence (commits, run IDs, metrics) and its status.
- **Status values:**
  - *established*: the evidence exists and the prior-art check is done;
  - *candidate*: the work is in progress, or the prior-art check is still pending;
  - *at risk*: a regression or prior art weakens the claim.
- A change that weakens an *established* claim blocks gate G9 (OD-2026-12-02b).
- Novelty wording follows OD-2026-11-07: the contribution is the integration and its operational properties, not any single component.

## Public priority evidence (OD-2026-12-02c)

**Remote:** the repository [sivaramakrishnan1002/TWINGUARD-AI](https://github.com/sivaramakrishnan1002/TWINGUARD-AI) is public (owner's decision). It is the `twinguard-ai-demo` remote; only the coordinator pushes.

**How this was checked:** each commit below was confirmed to be an ancestor of the public `main` by a read-only fetch on 2026-12-02. The public `main` was then at 4664d3f, committed 2026-11-30T12:54:04+05:30.

**Dates:** git records commit dates, not push dates. GitHub shows the commit date, and the branch's push history (GitHub activity) is the stronger push-time record if one is ever needed.

| Claim | First public commit(s) | Commit date (IST) | What it establishes |
|---|---|---|---|
| N1 | d987199 (B51) | 2026-11-10 10:09 | Live forecast scheduler: forecast to flood to impacts on the laptop (CR-021, 120 m) |
| N1 | d501438 (G6 / v1.0) | 2026-11-10 21:24 | The end-to-end system released as v1.0 |
| N1 | 70f5930 (B62) | 2026-11-17 09:46 | Live mode at citywide 30 m on the 4 GB GPU (CR-022) |
| N2 | 7de9f4f (B66) | 2026-11-17 15:44 | Forecast-model spread shown on live runs |
| N2 | 6427515, 80a068a (B68) | 2026-11-17 15:52 / 16:12 | Flood ensemble members (driest and median models) |
| N3 | d34d040 (A37) | 2026-11-29 15:35 | Citywide drivable network with per-grid edge cells and road tiles |
| N3 | ee19f34 (B81) | 2026-11-29 19:37 | Citywide road states (TGR1) and citywide routing served for every run |
| N3 | df8398b (B100) | 2026-11-30 12:33 | Routing p95 under 1.5 s |
| N4 | dab3099 (A39) | 2026-11-29 19:37 | Sentinel-1 SAR validation baseline |
| N4 | 34f5e76 (B84) | 2026-11-29 20:23 | IMERG observed rain against forcing |
| N4 | 7f6e1d8 (B85) | 2026-11-30 12:08 | Forecast skill of past live cycles |
| N5 | cb5da1d (C4 v3) | 2026-11-07 12:42 | SourceMode provenance labels in the contract |
| N10 | 3182b4e (B93) | 2026-12-02 19:11 | Citizen reports with model comparison. **Not yet public**: on the next push |
| Register | e443a48 (this file) | 2026-12-02 | The novelty register itself. **Not yet public**: on the next push |

**Candidates N6–N9** get their rows when their first commits land and are pushed. The coordinator keeps pushing milestone commits, and the Integrator re-checks and updates this table after each push.

## Existing claims

### N1. End-to-end forecast to impact on a 4 GB laptop
**What it is:** a single pipeline that takes the public numerical weather forecast and runs a citywide 30 m physics flood model on a consumer laptop GPU (RTX 3050, 4 GB). It then derives impacts on buildings, people and roads, and produces safe routes and generated alerts, every 3 hours.

**Why it is new:** most operational urban flood systems are national-centre or cloud services. Research models at this resolution usually run offline on workstations or clusters. TwinGuard does the whole chain on one free-tier laptop, with labelled provenance.

**Prior art:** *pending.* To compare: national flood forecasting services, open urban inundation codes (for example LISFLOOD-FP, HEC-RAS 2D, CADDIES and others), and city digital-twin demonstrators.

**Evidence:**
- **Live mode:** CR-022 and B62 (70f5930) run live at 30 m on v2.
- **Measured cycle:** 707.5 s, VRAM 294 MB (B61 evidence); whole live cycle 1,040 s with members (A38).
- **Memory:** worker peak 1,030 MB, whole-system peak at most 2,084 MB (A38, f9c111d).
- **Impacts and routing:** B81 and B100.
- **Alerts:** B91.

**Status:** candidate (prior art pending).

### N2. Forecast-model disagreement made visible, with flood ensemble members
**What it is:** live runs show the spread between ECMWF, UKMO and ICON rainfall (B66), and run extra 60 m flood members for the driest and median models (CR-023, B68). This turns forecast uncertainty into flood-extent uncertainty.

**Prior art:** *pending.*

**Evidence:**
- **Code:** 7de9f4f, 6427515 and 80a068a (B66, B68).
- **Measured cycle:** docs/trackb/B68_LIVE_MEMBERS_EVIDENCE.json.
- **Skill table:** B85 (7f6e1d8).

**Status:** candidate. It is strengthened by B108 (ENS 51 members).

### N3. Citywide road-level flood state with routing
**What it is:** for every run kind (replay, live, what-if), all 493,112 drivable edges in the CMA get a passable, blocked or unknown state. The state is served compactly (TGR1, 160–400 KB), and safe and normal routes are computed across the city in under 1.5 s.

**Prior art:** *pending.*

**Evidence:**
- **Network and edge cells:** A37 (d34d040), network cma_drive_v1.
- **Serving:** B81 (ee19f34, af5a762, 5896f21).
- **Routing:** B100 (df8398b, d8cfe52), p95 1.13 s.
- **Live check:** 2015 peak, 122,568 edges blocked (contract log 2026-11-29).

**Status:** candidate.

### N4. Continuous self-validation
**What it is:** the system checks itself against independent free data:
- Sentinel-1 SAR extents (A39);
- IMERG observed rain against the forcing (A40, B84);
- the per-model skill of every past live forecast (B85, B103 history);
- citizen reports compared with the model depth (B93).

All of it is labelled, with the small sample stated.

**Prior art:** *pending.*

**Evidence:**
- **A39 (dab3099):**

  | Event | CSI | POD | FAR |
  |---|---:|---:|---:|
  | 2015 | 0.049 | 0.888 | 0.951 |
  | 2021 | 0.016 | 0.522 | 0.984 |

  The comparison is timing-limited.
- **Observed rain (B84, 34f5e76):** 2015 IMERG/forcing ratio 1.005.
- **Forecast skill (B85):** live, n = 5.

**Status:** candidate. The scores must improve or stay the same through A50–A54.

### N5. Free and fully labelled provenance
**What it is:** every value carries its source mode. The modes are:
- SIMULATED;
- MODEL_FORECAST;
- OBSERVED_SATELLITE;
- REANALYSIS;
- PUBLISHED_SNAPSHOT;
- SCENARIO_INPUT;
- DERIVED;
- CITIZEN_REPORT;
- EMULATED (planned).

Assumptions are labelled ASSUMPTION, and the whole system runs on free data and services (OD-2026-12-02).

**Prior art:** *pending.*

**Evidence:**
- **Labels:** SourceMode in docs/api/ai-service.yaml.
- **Free basis:** OD-2026-12-02, with the free-basis table in the handbook (B116).

**Status:** candidate.

## Candidate claims (new in the final release)

| ID | Claim | Tasks | Status |
|---|---|---|---|
| N6 | Hot-start data assimilation on a laptop: each live cycle continues from the previous state, advanced with IMERG observed rain | A55, B107 | candidate (not built) |
| N7 | City-scale ensemble flood probability (51 ECMWF ENS members) on a laptop GPU | B108, B118 (and A56) | candidate (not built) |
| N8 | Physics-trained AI flood emulator for near-instant what-ifs, validated against the engine | A56, B112, B126 | candidate (not built) |
| N9 | Street-level downscaled visual twin (water following streets), labelled visual-only | A58, B113, B119 | candidate (not built) |
| N10 | Citizen flood reports cross-checked automatically against the model depth at the report's time and place | B93, B94 | candidate (B93 built, 3182b4e) |

## Prior-art check log

*Pending (I32).* Each entry will record the query, the source (paper, system or website) with a citation, what it does, and how TwinGuard differs.
