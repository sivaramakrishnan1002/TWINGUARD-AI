"""B93: citizen flood reports - validation, photo safety (type, size, bombs, EXIF/GPS stripped), moderation, comparison."""
from __future__ import annotations

import base64
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "ai-service"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image  # noqa: E402

from app import main  # noqa: E402
from app.v3 import reports  # noqa: E402


def jpeg_with_gps(size=(64, 48)) -> bytes:
    img = Image.new("RGB", size, (30, 90, 200))
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"          # Make
    exif[0x8825] = {2: (13.0, 4.0, 5.0)}  # GPSInfo: latitude
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif.tobytes())
    return out.getvalue()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TWINGUARD_V3_RUNS", str(tmp_path / "runs"))
    reports._RECENT.clear()
    reports._DAY.clear()
    return TestClient(main.app)


BODY = {"lon": 80.22, "lat": 13.01, "water_level_class": "knee"}


def test_submit_moderate_and_publish(client):
    r = client.post("/v3/reports", json={**BODY, "note": "near the bus stop", "photo_base64": b64(jpeg_with_gps())})
    assert r.status_code == 202, r.text
    rid = r.json()["report_id"]
    assert r.json()["state"] == "pending" and "unverified" in r.json()["disclaimer"]
    assert client.get("/v3/reports").json()["reports"] == []  # pending is never public
    assert client.get(f"/v3/reports/{rid}/photo.jpg").status_code == 404
    assert reports.main(["approve", rid]) == 0
    body = client.get("/v3/reports").json()
    rep = body["reports"][0]
    assert rep["report_id"] == rid and rep["source_mode"] == "CITIZEN_REPORT" and rep["verified"] is False
    assert rep["location"] == {"lon": 80.22, "lat": 13.01} and rep["depth_range_m"] == [0.15, 0.5]
    assert "note" not in rep and rep["model_comparison"]["agreement"] == "no_run"  # no live run covers the time
    photo = client.get(f"/v3/reports/{rid}/photo.jpg")
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(photo.content)) as img:
        assert img.format == "JPEG" and not img.getexif() and "exif" not in img.info  # EXIF and GPS removed
    raw = (Path(reports._dir()) / "photos" / f"{rid}.jpg").read_bytes()
    assert b"PhoneMaker" not in raw and b"GPS" not in raw


def test_rejected_stays_on_record_never_public(client):
    rid = client.post("/v3/reports", json=BODY).json()["report_id"]
    assert reports.main(["reject", rid, "--reason", "duplicate"]) == 0
    assert client.get("/v3/reports").json()["reports"] == []
    assert reports.all_reports()[rid]["state"] == "rejected" and reports.all_reports()[rid]["reason"] == "duplicate"


def test_personal_fields_and_bad_values_rejected(client):
    for extra in ({"name": "A"}, {"phone": "+91 9000000000"}, {"email": "a@b.c"}):
        assert client.post("/v3/reports", json={**BODY, **extra}).status_code == 422
    assert client.post("/v3/reports", json={**BODY, "water_level_class": "roof"}).status_code == 422
    assert client.post("/v3/reports", json={**BODY, "lon": 79.0}).status_code == 422
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = (datetime.now(timezone.utc) - timedelta(hours=80)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert client.post("/v3/reports", json={**BODY, "observed_at": future}).status_code == 422
    assert client.post("/v3/reports", json={**BODY, "observed_at": old}).status_code == 422
    assert client.post("/v3/reports", json={**BODY, "observed_at": "yesterday"}).status_code == 422
    assert client.post("/v3/reports", json={**BODY, "note": "x" * 281}).status_code == 422


@pytest.mark.parametrize("payload,status", [
    (b"GIF89a" + b"\x00" * 100, 415),                               # wrong type
    (b"\xff\xd8\xff" + b"<?php system($_GET['c']); ?>" * 10, 415),   # JPEG magic, not an image (polyglot / script)
    (b"\x89PNG\r\n\x1a\n" + b"\x00" * 50, 415),                      # truncated PNG
    (b"MZ\x90\x00" + b"\x00" * 100, 415),                            # executable
])
def test_malicious_uploads(client, payload, status):
    r = client.post("/v3/reports", json={**BODY, "photo_base64": b64(payload)})
    assert r.status_code == status, r.text
    assert not list((Path(reports._dir()) / "photos").glob("*"))


def test_bad_base64_oversize_and_bomb(client, monkeypatch):
    assert client.post("/v3/reports", json={**BODY, "photo_base64": "not base64!!"}).status_code == 422
    monkeypatch.setattr(reports, "MAX_PHOTO_BYTES", 1000)
    assert client.post("/v3/reports", json={**BODY, "photo_base64": b64(jpeg_with_gps((400, 400)))}).status_code == 413
    monkeypatch.setattr(reports, "MAX_PHOTO_BYTES", 5 * 2**20)
    monkeypatch.setattr(reports, "MAX_PHOTO_PIXELS", 100)  # a tiny file that decodes to many pixels
    bomb = io.BytesIO()
    Image.new("L", (2000, 2000)).save(bomb, "PNG")
    assert client.post("/v3/reports", json={**BODY, "photo_base64": b64(bomb.getvalue())}).status_code == 413
    r = client.post("/v3/reports", json={**BODY, "photo_base64": "A" * 10}, headers={"content-length": str(8 * 2**20)})
    assert r.status_code in (400, 413)


def test_large_photo_is_downscaled(client):
    img = io.BytesIO()
    Image.new("RGB", (4000, 1000), (0, 0, 0)).save(img, "JPEG")
    rid = client.post("/v3/reports", json={**BODY, "photo_base64": b64(img.getvalue())}).json()["report_id"]
    with Image.open(Path(reports._dir()) / "photos" / f"{rid}.jpg") as out:
        assert max(out.size) == 2048


def test_rate_limit_per_client(client):
    for _ in range(reports.PER_CLIENT_HOUR):
        assert client.post("/v3/reports", json=BODY).status_code == 202
    r = client.post("/v3/reports", json=BODY)
    assert r.status_code == 429 and int(r.headers.get("retry-after", "1")) > 0
    stored = (Path(reports._dir()) / "reports.jsonl").read_text()
    assert "testclient" not in stored  # the client address is never stored


def test_comparison_classes():
    rep = {"water_level_class": "knee"}
    for depth, want in ((0.05, "model_lower"), (0.3, "consistent"), (0.8, "model_higher")):
        lo, hi = reports.CLASSES["knee"]
        got = "model_lower" if depth < lo else "model_higher" if hi is not None and depth > hi else "consistent"
        assert got == want
    assert reports.CLASSES["chest_or_above"] == [1.0, None] and rep


def test_comparison_with_a_live_run(tmp_path, monkeypatch):
    """A report inside a live run's window and domain is compared with the model depth at that cell and frame."""
    from test_v3_live import env as _env  # noqa: F401 - documents the fixture source
    from app.v3.runs import MANAGER
    doc = {"run_id": "sim-20990101T000000Z-00000001", "mode": "live", "state": "completed", "created_at": "2099-01-01T00:00:00Z",
           "frames": [{"index": 0, "valid_time_utc": "2099-01-01T00:00:00Z"}, {"index": 1, "valid_time_utc": "2099-01-01T01:00:00Z"}]}
    monkeypatch.setattr(MANAGER, "list", lambda: [doc])
    import numpy as np
    from app.v3 import router as R

    class G:
        active = np.ones((10, 10), bool)

        def grid_spec(self):
            return {"origin_x_m": 0.0, "origin_y_m": 1000.0, "cell_size_m": 100, "rows": 10, "cols": 10}
    monkeypatch.setattr(R, "_grid_doc", lambda d: G())
    monkeypatch.setattr(R, "_depth", lambda d, k: np.full((10, 10), 0.3 if k == 1 else 0.0))
    monkeypatch.setattr("app.v3.binary.lonlat_to_utm44", lambda lon, lat: (450.0, 550.0))
    rep = {"lon": 80.2, "lat": 13.0, "observed_at": "2099-01-01T00:50:00Z", "water_level_class": "knee"}
    c = reports.compare(rep)
    assert c["run_id"] == doc["run_id"] and c["frame_index"] == 1 and c["model_depth_m"] == 0.3 and c["agreement"] == "consistent"
    assert reports.compare({**rep, "water_level_class": "chest_or_above"})["agreement"] == "model_lower"
    assert reports.compare({**rep, "observed_at": "2099-01-02T00:00:00Z"})["agreement"] == "no_run"
