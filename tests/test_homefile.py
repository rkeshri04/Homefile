"""Offline tests (no network)."""
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import numpy as np
import pytest

from homefile import engine, geo, net, server
from homefile.models import Finding, Place, level_from
from homefile.playbook import actions, rights
from homefile.sources import imagery

N = int(2 * imagery.HALF / imagery.GRID)


def scene(veg_ring=(0, 0), house_r=8.0, veg_value=True):
    """Synthetic NAIP stack: grey roof disc, bare ground, and a ring of green vegetation."""
    c = (N - 1) / 2
    yy, xx = np.mgrid[0:N, 0:N]
    r = np.hypot(yy - c, xx - c) * imagery.GRID
    a = np.zeros((4, N, N), "float32")
    a[:] = np.array([120, 115, 110, 115])[:, None, None]          # roof: grey, flat NIR
    ground = r > house_r
    a[:, ground] = np.array([150, 130, 100, 140])[:, None]         # bare soil
    lo, hi = veg_ring
    ring = (r > house_r + lo) & (r <= house_r + hi)
    a[:, ring] = np.array([50, 80, 45, 170])[:, None]              # healthy plants
    return a


def test_house_outline_is_found_and_zones_measured_from_it():
    z = imagery.analyse(scene(veg_ring=(1.6, 9.0)))   # vegetation 5–30 ft from the walls
    assert z["house_detected"]
    assert 150 < z["house_area_m2"] < 260                # π·8² ≈ 201 m²
    assert z["zone0"]["vegetation"] < 0.15
    assert z["zone1"]["vegetation"] > 0.9
    assert z["zone2"]["vegetation"] < 0.05


def test_bare_lot_has_no_vegetation():
    z = imagery.analyse(scene())
    assert all(z[k]["vegetation"] == 0 for k in ("zone0", "zone1", "zone2"))


def test_dry_grass_is_not_a_roof():
    a = scene()
    a[:] = np.array([140, 125, 95, 200])[:, None, None]  # dry grass everywhere: low NDVI, bright NIR
    assert not imagery.analyse(a)["house_detected"]
    assert imagery._blobs(a) == []


def test_level_from():
    cuts = [1, 2, 3, 4]
    assert [level_from(v, cuts) for v in (0, 1, 2.5, 3.9, 9)] == [0, 1, 2, 3, 4]


def test_coordinates_are_accepted_as_an_address():
    assert geo.search("40.0438, -105.3412") == [{"label": "40.04380, -105.34120", "lat": 40.0438, "lon": -105.3412}]


def F(id, peril, level, **metrics):
    return Finding(id=id, peril=peril, title=id, level=level, metrics=metrics)


ZONES = dict(image_date="2024-06-01", zone0_vegetation=0.6, zone1_vegetation=0.7, zone1_dense_vegetation=0.5,
             zone2_dense_vegetation=0.5)


def test_garden_vegetation_does_not_create_wildfire_risk_in_a_city():
    fs = [F("wildfire-usfs", "wildfire", 0), F("nri-wildfire", "wildfire", 0), F("wildfire-history", "wildfire", 0),
          F("wildfire-zones", "wildfire", 4, **ZONES), F("wildfire-wildland", "wildfire", 4)]
    d = engine.assemble(Place(29.7, -95.4, state="TX"), fs)
    wf = next(p for p in d["summary"]["perils"] if p["peril"] == "wildfire")
    assert wf["level"] == 0
    assert not [a for a in d["actions"] if a["peril"] == "wildfire"]


def test_vegetation_raises_a_real_wildfire_hazard_and_drives_actions():
    fs = [F("wildfire-usfs", "wildfire", 3), F("nri-wildfire", "wildfire", 3),
          F("wildfire-zones", "wildfire", 4, **ZONES)]
    d = engine.assemble(Place(40.0, -105.3, state="CO"), fs)
    wf = next(p for p in d["summary"]["perils"] if p["peril"] == "wildfire")
    assert wf["level"] == 4
    titles = [a["title"] for a in d["actions"]]
    assert titles[0].startswith("Make the first 5 ft")
    assert any("Thin shrubs" in t for t in titles)
    assert "Wildfire" in d["summary"]["message"] or "wildfire" in d["summary"]["message"]


def test_flood_zone_actions():
    sfha = F("flood-zone", "flood", 3, special_flood_hazard_area=True)
    sfha.headline = "Zone AE"
    assert any("LOMA" in a["title"] for a in actions([sfha], "TX"))
    x = F("flood-zone", "flood", 0, special_flood_hazard_area=False)
    many = F("flood-claims", "flood", 3)
    many.headline = "lots of claims"
    assert any("30-day" in a["title"] for a in actions([x, many], "CO"))
    assert not actions([x, F("flood-claims", "flood", 0)], "CO")


def test_state_rights():
    assert any("HB25-1182" in i["title"] for i in rights("CO")["items"])
    assert rights("OH")["regulator"]["url"].startswith("https://content.naic.org")


def test_seal_detects_tampering():
    d = engine.assemble(Place(40.0, -105.3, state="CO"), [F("wildfire-usfs", "wildfire", 3)])
    assert engine.check_seal(d)["valid"]
    d["findings"][0]["level"] = 0
    r = engine.check_seal(d)
    assert not r["valid"] and r["altered"] == ["wildfire-usfs"]
    d2 = engine.assemble(Place(1, 1), [F("x", "flood", 1)])
    d2["summary"]["message"] = "All fine"
    assert not engine.check_seal(d2)["valid"]


def test_home_files_use_local_storage_outside_vercel(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "STORE", tmp_path)
    for name in ("VERCEL", "VERCEL_ENV", *engine._BLOB_CREDENTIALS):
        monkeypatch.delenv(name, raising=False)
    d = {"id": "test-file_1", "summary": {"message": "saved"}}

    engine.save(d)

    assert engine.load(d["id"]) == d


def test_home_files_use_private_vercel_blob(monkeypatch):
    from vercel.blob import sync as blob

    monkeypatch.setenv("BLOB_STORE_ID", "store_test")
    saved = {}

    def put_blob(pathname, body, **kwargs):
        saved[pathname] = body
        assert kwargs == {"access": "private", "content_type": "application/json"}

    def get_blob(pathname, **kwargs):
        assert kwargs == {"access": "private"}
        return SimpleNamespace(body=saved[pathname])

    monkeypatch.setattr(blob, "put_blob", put_blob)
    monkeypatch.setattr(blob, "get_blob", get_blob)
    d = {"id": "test-file_1", "summary": {"message": "saved"}}

    engine.save(d)

    assert engine.load(d["id"]) == d
    assert "homefile/files/test-file_1.json" in saved


def test_vercel_without_blob_storage_fails_clearly(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    for name in engine._BLOB_CREDENTIALS:
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(RuntimeError, match="Vercel Blob"):
        engine.save({"id": "test-file"})


def test_vercel_source_cache_uses_writable_tmp_directory(monkeypatch):
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setenv("HOMEFILE_CACHE", "/vercel/path0/data/cache")

    assert str(net._cache_dir()) == "/tmp/homefile-cache"


def test_source_request_succeeds_if_cache_cannot_be_written(tmp_path, monkeypatch):
    cache_file = tmp_path / "cache-is-a-file"
    cache_file.write_text("not a directory")
    monkeypatch.setattr(net, "_cache_dir", lambda: cache_file)

    class Response:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"result": "ok"}

    class Client:
        def get(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr(net, "_client", Client())

    assert net.get_json("https://example.invalid", retries=0) == {"result": "ok"}


def test_report_stream_surfaces_file_save_failure(monkeypatch):
    place = Place(40, -105)
    monkeypatch.setattr(server.geo, "place_at", lambda *_: place)
    monkeypatch.setattr(server.engine, "task_names", lambda: [])
    monkeypatch.setattr(server.engine, "gather", lambda _: iter(()))
    monkeypatch.setattr(server.engine, "assemble", lambda *_: {"id": "test"})

    def fail_save(_):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(server.engine, "save", fail_save)
    response = TestClient(server.app).post("/api/report", json={"lat": 40, "lon": -105})
    events = [json.loads(line) for line in response.text.splitlines()]

    assert events[-1]["type"] == "error"
