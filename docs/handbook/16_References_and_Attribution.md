# References and attribution

<!-- B55 refresh -->
## Data sources and services (G6 checklist §3)

**Status: accepted as recorded (G6 item M7, OD-2026-11-10b).** The CFM-DSS dashboard is "cited as source, no published terms". The Round 5 rows below — Google Open Buildings, Google Earth Engine and Mapbox — were added for v1.1 under OD-2026-11-14 §2 (B69, 17 Nov 2026). The licence and terms column records the terms followed, not a legal opinion. [repo: `docs/master/G6_OWNER_DECISION_CHECKLIST.md` §3, `docs/master/FINAL_YEAR_OWNER_DECISIONS.md`]

| Source | Use in the project | Licence or terms to confirm | Attribution |
|---|---|---|---|
| OpenStreetMap (Geofabrik extract) | Roads, buildings, facilities, shelters | ODbL 1.0 | "© OpenStreetMap contributors" |
| WorldPop | Population exposure | CC BY 4.0 | WorldPop citation |
| Copernicus GLO-30 DEM | Terrain (engine surface) | Copernicus DEM licence (free, with attribution) | "© DLR e.V. 2010–2014 and © Airbus Defence and Space GmbH 2014–2018, provided under COPERNICUS by the European Union and ESA" |
| GPM IMERG (NASA) | Event rainfall totals | NASA open data | NASA GES DISC citation |
| ERA5 (Copernicus C3S) | Hourly rainfall shape | Copernicus licence | C3S citation |
| Open-Meteo | Forecast rainfall (live and forecast runs), weather panel | Free non-commercial use; data CC BY 4.0 | "Weather data by Open-Meteo.com" |
| CFM-DSS public dashboard (Tamil Nadu) | Reservoir snapshot (`PUBLISHED_SNAPSHOT`); A28 coupling input | **No formal terms published.** CR-016/CR-021 bounds apply: at most daily, no redistribution of raw responses, no endorsement claim. | Source name, with no endorsement claim |
| UNOSAT / HDX flood extents | Labels (tier A) | UNOSAT terms (HDX) | UNOSAT citation |
| Sentinel-1 (ESA Copernicus) | SAR diagnostics | Copernicus open licence | "Contains modified Copernicus Sentinel data" |
| NRSC/NDEM flood maps (2021, 2023) | Diagnostic out-of-event check | Government publication; confirm reuse terms | NRSC citation |
| Kaggle Chennai reservoir levels | Track B replay | Dataset licence on Kaggle (confirm) | Dataset citation |
| Google Map Tiles / Photorealistic 3D Tiles | 3D city in the UI | Google Maps Platform terms (attribution and logo visible; no caching beyond the terms) | On-map Google attribution and logo (kept visible) |
| CesiumJS / Cesium ion | 3D engine and terrain (*Satellite 3D* view) | CesiumJS Apache-2.0; Cesium ion terms (free tier, non-commercial) | Cesium credit (on map) |
| **Google Open Buildings v3 (polygons)** and **Open Buildings 2.5D Temporal (2023)** | Building footprints (confidence ≥ 0.7) and modelled heights for the 3D twin (about 1.69 M buildings in the CMA) | CC BY 4.0 / ODbL v1.0, as published by Google Research | "Buildings: Google Open Buildings 2.5D (CC BY 4.0)", visible on the map |
| **Google Earth Engine** | One-time export of the Open Buildings footprints and heights (project `twinguard-ee`) | Earth Engine terms of service; registered for non-commercial (Community tier) use, no billing. Only the exported building attributes are kept, git-ignored. | Dataset attribution as above |
| **Mapbox GL JS and Mapbox Standard style** | Centre map of the 3D twin (basemap, camera, rendering) | Mapbox Terms of Service (Mapbox GL JS v2+ is not open source); free-tier public token kept in git-ignored `.env.local`, URL-restricted for any shared build | Mapbox logo and "© Mapbox © OpenStreetMap", visible on the map |
| Copernicus GLO-30 DEM, pit-filled (`citywide_30m_v2`) | 30 m engine grid with 15,088 DEM pits raised by rule A31-PITFILL-v1 | Copernicus DEM licence (derived product) | Copernicus DEM notice as above |
| Census data (if used) | — | Confirm whether any census table is used; WorldPop is the population source | — |

### Software (open source)

| Component | Licence |
|---|---|
| Python, NumPy, SciPy, FastAPI, Uvicorn, Pydantic, httpx | PSF / BSD / MIT (per package) |
| PyTorch (optional GPU backend) | BSD-3-Clause; NVIDIA CUDA runtime under NVIDIA's EULA |
| React, Vite, Tailwind CSS | MIT |
| CesiumJS | Apache-2.0 |
| three.js (water and particle layers) | MIT |
| Mapbox GL JS | Mapbox Terms of Service (proprietary since v2) |
| Earth Engine Python API (`earthengine-api`, export tool only) | Apache-2.0; service under the Earth Engine terms |
| nginx | BSD-2-Clause |
| Docker Desktop | Docker subscription terms (personal/educational use) |

The UI keeps the Open-Meteo, OpenStreetMap, Mapbox, Google Open Buildings, Google and Cesium credits visible. The handbook contains no keys or tokens.

---

## Literature supplied by the user

The list below reproduces bibliographic leads and links from the planning brief. The links have not been opened for this handbook, and the works were described as reviewed by title/abstract only unless noted. Verify authors, title, year, venue, DOI, methods and findings from the source before citing in a thesis. [user; unverified]

| Topic | Supplied reference / URL | Review status |
|---|---|---|
| Digital twins | Remote Sensing 17(17):3104 (2025), “Digital Twin Technology for Urban Flood Risk Management: A Systematic Review of Remote Sensing Applications and Early Warning Systems” — https://www.mdpi.com/2072-4292/17/17/3104 | Title/abstract only |
| Digital twins | Taghikhah et al. (2025), “Digital twin-based decision support systems for natural disaster management: a systematic review” — https://opus.lib.uts.edu.au/handle/10453/191018 | Title/abstract only |
| Visualisation | University of Hertfordshire (2024), flood-risk visualisation review — https://uhra.herts.ac.uk/handle/2299/27036 | Title/abstract only |
| Generative AI | Razavi et al. (2024), generative-AI-aided flood twin — https://sciforum.net/paper/18887 | Title/abstract only |
| Chennai flood | Global NEST (2025), Chennai flood prediction — https://journal.gnest.org/publication/gnest_07113 | Title/abstract only |
| Chennai flood | IEEE SPICES (2024), Chennai 2023 susceptibility mapping — https://researcher.manipal.edu/en/publications/machine-learning-for-flood-susceptibility-mapping-of-the-chennai-/ | Title/abstract only |
| Chennai terrain | Discover Cities (2026), Chennai topographic monitoring/simulation — https://link.springer.com/article/10.1007/s44327-026-00238-8 | Title and venue only |
| Chennai SAR | IIT Madras page on Sentinel-1A flood mapping — https://www.iitm.ac.in/hi/node/15988 | Date not shown; page lead |
| Forecast | Pianforini et al. (2024), transformer flood maps for dam-break scenarios — https://air.unipr.it/handle/11381/2977152 | Title/abstract only |
| Forecast | FloodSformer (2025) — https://air.unipr.it/handle/11381/3029614 | Title/abstract only |
| Forecast | Lou et al. (2026), CNN-ConvLSTM urban flood forecasting — https://hess.copernicus.org/articles/30/1625/2026/ | Title/abstract only |
| Uncertainty | Peng et al. (2025), Bayesian deep learning for disaster prediction — https://doi.org/10.3389/fams.2025.1653562 | Title/abstract only |
| Uncertainty | Albared, Beise and Stueber (2025), Natural Hazards — https://ideas.repec.org/a/spr/nathaz/v121y2025i16d10.1007_s11069-025-07527-2.html | Title/abstract only |
| Uncertainty | Saberian et al. (2026), EGU abstract — https://meetingorganizer.copernicus.org/EGU26/EGU26-15829.html | Abstract lead |
| Satellite | TerraMind flood-mapping preprint (2025) — https://arxiv.org/abs/2512.02055v1 | Preprint lead |
| Satellite | Presto sensor-adaptive flood-mapping preprint (2025) — https://arxiv.org/pdf/2509.23035 | Preprint lead |
| Evacuation | Huang et al. (2024), heuristic evacuation pathfinding — https://www.iahr.org/library/info?pid=30060 | Supplied link marked for verification |
| Evacuation | Yoon and Lee (2026), flood-aware evacuation after dam collapse, DOI 10.9798/kosham.2026.26.3.123 | Citation supplied; verify |
| Network impacts | Dynamic building-road-emergency-service flood network (2024) — https://trid.trb.org/View/2364223 | Title/abstract lead |
| Evacuation | ASCE (2024), safe evacuation/rescue framework, DOI 10.1061/9780784485248.017 | Citation supplied; verify |
| Chennai background | CAG Report No. 4 of 2017 — https://cag.gov.in/uploads/download_audit_report/2016/Executive_summary_of_Report_No_4_of_2017_-_Performance_Audit_of_Flood_Management_and_Response_in_Chennai_.pdf | Executive summary collected; not full report |
| Chennai background | IISc ICWaR rapid assessment — https://researchmatters.in/article/2015-chennai-floods-%E2%80%93-rapid-assessment | Supplied background link; verify |

## Data-source URLs and attribution notes

The exact per-file records are in `docs/DATA_MANIFEST.csv` and raw `DOWNLOAD_LOG.txt` files. Key source links include: DataMeet boundary (https://github.com/datameet/Municipal_Spatial_Data); UNOSAT product 1039 (https://unosat.org/products/1039); NRSC/NDEM PDFs (https://www.nrsc.gov.in/ and https://ndem.nrsc.gov.in/); Open-Meteo (https://open-meteo.com/); NASA POWER (https://power.larc.nasa.gov/); Copernicus DEM (https://copernicus-dem-30m.s3.amazonaws.com/readme.html); Geofabrik (https://download.geofabrik.de/asia/india.html); ESA WorldCover (https://esa-worldcover.org/en/data-access); WorldPop (https://data.worldpop.org/); OpenCity (https://data.opencity.in/); Global Flood Database (https://global-flood-database.cloudtostreet.info/); Kaggle dataset (https://www.kaggle.com/sudalairajkumar/chennai-water-management); CWC (https://cwc.gov.in/); and CAG (https://cag.gov.in/). Source/date/terms vary per resource; consult the manifest, not this shortened list. [repo: `docs/DATA_MANIFEST.csv`]

Attribution reminders recorded by the project: OSM data require ODbL attribution/share-alike compliance; Copernicus DEM requires its attribution notice; WorldCover and WorldPop are noted CC BY 4.0; GFD is CC BY-NC 4.0; UNOSAT has a non-commercial share-alike note; NRSC PDFs say “For official use” and have redistribution limits; some NASA POWER, CWC, CAG and Sentinel-specific terms remain unconfirmed. Do not redistribute unless the applicable terms are checked. [repo: `docs/DATA_MANIFEST.csv`, `docs/OSM_COUNTS.md`, `docs/MANUAL_TODO.md`]
