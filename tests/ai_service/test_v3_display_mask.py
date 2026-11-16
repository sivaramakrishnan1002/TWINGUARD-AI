"""B61 (CR-022): A31 display mask served as TGV3 kind 3 (mask) binary and tiles on the citywide 30 m lattice."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))

from app import main  # noqa: E402
from app.v3 import binary, router, static  # noqa: E402

ROWS, COLS = 300, 520  # two tile rows, three tile columns at level 0
SPEC = {"crs": "EPSG:32644", "origin_x_m": 390000.0, "origin_y_m": 1471620.0, "cell_size_m": 30, "rows": ROWS, "cols": COLS,
        "bbox_wgs84": [79.98, 13.15, 80.12, 13.23]}


class StubGrid:
    def grid_spec(self):
        return dict(SPEC)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    cls = np.full((ROWS, COLS), 255, np.uint8)
    cls[:200, 256:512] = 0
    cls[10:20, 300:310] = 1
    cls[30:40, 300:310] = 2
    cls[50:52, 300:302] = 3
    cls[60:70, 300:310] = 4
    path = tmp_path / "display_mask_citywide_30m.npz"
    np.savez_compressed(path, cell_class=cls)
    monkeypatch.setenv("TWINGUARD_V3_DISPLAY_MASK", str(path))
    monkeypatch.setattr(router, "_grid", lambda request=None, engine=None: StubGrid())
    static.clear_cache()
    yield TestClient(main.app), cls
    static.clear_cache()


def _unpack(response):
    assert response.status_code == 200 and response.headers["content-type"] == "application/octet-stream"
    kind, header, payload = binary.unpack(response.content)
    assert kind == binary.KIND_MASK
    return header, np.frombuffer(payload, np.uint8).reshape(header["window"]["rows"], header["window"]["cols"])


def test_full_mask_header_and_payload(client):
    c, cls = client
    header, data = _unpack(c.get("/v3/static/display-mask.bin"))
    assert np.array_equal(data, cls)
    assert header["format"] == "TGV3" and header["kind"] == "mask" and header["layer"] == "a31_display_mask"
    assert header["source_mode"] == "STATIC_REFERENCE" and header["encoding"]["dtype"] == "uint8" and header["encoding"]["nodata"] == 255
    assert header["classes"]["4"] == "dem_artefact" and header["classes"]["255"] == "outside"
    assert header["display_rules"]["3"] == "hide" and header["display_rules"]["depth_colour_cap_m"] == 3
    assert header["source"]["task"] == "A31" and len(header["source"]["sha256"]) == 64
    assert header["grid"]["rows"] == ROWS and header["grid"]["cols"] == COLS and header["grid"]["cell_size_m"] == 30


def test_stride_and_bbox(client):
    c, cls = client
    header, data = _unpack(c.get("/v3/static/display-mask.bin", params={"stride": 4}))
    assert np.array_equal(data, cls[::4, ::4]) and header["window"]["stride"] == 4 and header["grid"]["cell_size_m"] == 120
    header, data = _unpack(c.get("/v3/static/display-mask.bin", params={"bbox": "80.0,13.17,80.05,13.2"}))
    w = header["window"]
    assert np.array_equal(data, cls[w["row0"]:w["row0"] + w["rows"], w["col0"]:w["col0"] + w["cols"]])


def test_tiles_align_with_depth_tiles(client):
    c, cls = client
    header, data = _unpack(c.get("/v3/static/display-mask-tiles/0/0/1"))
    assert np.array_equal(data, cls[0:256, 256:512]) and header["tile"] == {"level": 0, "ty": 0, "tx": 1, "size": 256}
    assert c.get("/v3/static/display-mask-tiles/0/0/0").status_code == 204  # all outside
    header, data = _unpack(c.get("/v3/static/display-mask-tiles/1/0/0"))
    assert np.array_equal(data, cls[0:512:2, 0:512:2])
    assert c.get("/v3/static/display-mask-tiles/0/9/0").status_code == 404
    assert c.get("/v3/static/display-mask-tiles/5/0/0").status_code == 422


def test_errors(client, monkeypatch, tmp_path):
    c, _ = client
    for path in ("/v3/static/display-mask.bin", "/v3/static/display-mask-tiles/0/0/1"):
        r = c.get(path, params={"cell_m": 60})
        assert r.status_code == 404 and "no display mask" in r.json()["detail"].lower()
    assert c.get("/v3/static/display-mask.bin", params={"stride": 17}).status_code == 422
    assert c.get("/v3/static/display-mask.bin", params={"bbox": "80.1,13.2,80.0,13.1"}).status_code == 422
    assert c.get("/v3/static/wards").status_code in (200, 503)  # /static/{layer} still routes
    monkeypatch.setenv("TWINGUARD_V3_DISPLAY_MASK", str(tmp_path / "missing.npz"))
    assert c.get("/v3/static/display-mask.bin").status_code == 503


def test_mask_per_grid_version(client, monkeypatch, tmp_path):
    """B61: v1 (A31) and v2 (A32) masks are served for their own grids; the default stays v1."""
    c, cls = client
    v2 = cls.copy()
    v2[60:70, 300:305] = 0  # A32 differs only in class 4
    path = tmp_path / "display_mask_citywide_30m_v2.npz"
    np.savez_compressed(path, cell_class=v2)
    monkeypatch.setenv("TWINGUARD_V3_DISPLAY_MASK_V2", str(path))
    header, data = _unpack(c.get("/v3/static/display-mask.bin"))
    assert np.array_equal(data, cls) and header["grid_version"] == "v1" and header["grid_name"] == "citywide_30m"
    assert header["source"]["task"] == "A31"
    header, data = _unpack(c.get("/v3/static/display-mask.bin", params={"grid_version": "v2"}))
    assert np.array_equal(data, v2) and header["grid_version"] == "v2" and header["grid_name"] == "citywide_30m_v2"
    assert header["source"] == {**header["source"], "task": "A32", "commit": "57e6151"}
    header, data = _unpack(c.get("/v3/static/display-mask-tiles/0/0/1", params={"grid_version": "v2"}))
    assert np.array_equal(data, v2[0:256, 256:512]) and header["grid_version"] == "v2"
    assert c.get("/v3/static/display-mask.bin", params={"grid_version": "v3"}).status_code == 422
    monkeypatch.setenv("TWINGUARD_V3_DISPLAY_MASK_V2", str(tmp_path / "missing.npz"))
    assert c.get("/v3/static/display-mask.bin", params={"grid_version": "v2"}).status_code == 503


def test_v2_mask_defaults_next_to_v1(client, monkeypatch, tmp_path):
    """The local launcher sets only TWINGUARD_V3_DISPLAY_MASK; the A32 file next to it serves grid_version=v2."""
    c, cls = client
    monkeypatch.delenv("TWINGUARD_V3_DISPLAY_MASK_V2", raising=False)
    np.savez_compressed(tmp_path / "display_mask_citywide_30m_v2.npz", cell_class=cls)
    header, data = _unpack(c.get("/v3/static/display-mask.bin", params={"grid_version": "v2"}))
    assert header["grid_version"] == "v2" and np.array_equal(data, cls)
