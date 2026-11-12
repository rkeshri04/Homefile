"""Defensible space from aerial imagery: vegetation in the 0–5 ft, 5–30 ft and 30–100 ft zones.

Uses USDA NAIP (0.3–1 m, 4-band, every 2–3 years) from Microsoft Planetary Computer. The house outline is
found as the non-vegetated blob under the pin; distances are measured from its edge, like an inspector would.
"""
from __future__ import annotations

import base64
import io
import math
import os
from datetime import date

import numpy as np
from PIL import Image
from scipy import ndimage

from ..models import Finding, Place, level_from
from ..net import get_json, now_iso

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/naip"
FT = 0.3048
ZONES = [("zone0", "0–5 ft", 0, 5 * FT), ("zone1", "5–30 ft", 5 * FT, 30 * FT), ("zone2", "30–100 ft", 30 * FT, 100 * FT)]
HALF = 40.0          # metres either side of the house analysed
GRID = 0.5           # metres per analysis pixel
GDAL_ENV = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                GDAL_HTTP_MAX_RETRY="3", GDAL_HTTP_RETRY_DELAY="1", GDAL_HTTP_TIMEOUT="40", VSI_CACHE="TRUE")
if os.environ.get("SSL_CERT_FILE"):
    GDAL_ENV["CURL_CA_BUNDLE"] = os.environ["SSL_CERT_FILE"]


def _scenes(p: Place) -> list[dict]:
    body = {"collections": ["naip"], "intersects": {"type": "Point", "coordinates": [p.lon, p.lat]},
            "limit": 20, "sortby": [{"field": "datetime", "direction": "desc"}]}
    feats = get_json(STAC, post=body, ttl_days=7).get("features", [])
    by_year: dict[str, dict] = {}
    for f in feats:
        y = f["properties"]["datetime"][:4]
        by_year.setdefault(y, f)
    return [by_year[y] for y in sorted(by_year, reverse=True)]


def _read(item: dict, p: Place, token: str) -> np.ndarray:
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds
    dlat, dlon = HALF / 111_320, HALF / (111_320 * math.cos(math.radians(p.lat)))
    n = int(2 * HALF / GRID)
    with rasterio.Env(**GDAL_ENV), rasterio.open(item["assets"]["image"]["href"] + "?" + token) as ds:
        b = transform_bounds("EPSG:4326", ds.crs, p.lon - dlon, p.lat - dlat, p.lon + dlon, p.lat + dlat)
        win = from_bounds(*b, transform=ds.transform)
        a = ds.read(window=win, out_shape=(ds.count, n, n), resampling=Resampling.bilinear,
                    boundless=True, fill_value=0)
    return a.astype("float32")


def footprint(not_roof: np.ndarray, rgb: np.ndarray, dark_shadow: np.ndarray) -> tuple[np.ndarray, bool]:
    """The roof under the pin, grown over pixels of the same colour; else a 9 m disc.

    Colour-matching stops the outline leaking into bare soil, paving or a gravel strip beside the walls.
    """
    n = not_roof.shape[0]
    c = n // 2
    yy, xx = np.mgrid[0:n, 0:n]
    r = np.hypot(yy - c, xx - c) * GRID
    hard = ~not_roof & ~dark_shadow
    seed = hard & (r <= 3)
    if seed.sum() >= 8:
        # Sunlit and shaded roof faces differ in brightness but share a hue; soil and paving usually don't.
        total = np.maximum(rgb.sum(axis=0), 1)
        chroma = rgb / total
        tone_c = np.median(chroma[:, seed], axis=1)
        tone_b = float(np.median(total[seed]))
        same = (hard & (np.abs(chroma - tone_c[:, None, None]).mean(axis=0) < 0.03)
                & (total > 0.55 * tone_b) & (total < 1.7 * tone_b))
        same = ndimage.binary_opening(same, iterations=2)
        lab, _ = ndimage.label(same)
        ids = [i for i in np.unique(lab[seed & (lab > 0)])]
        best = None
        for i in ids:
            m = lab == i
            area = m.sum() * GRID * GRID
            if 40 <= area <= 1500 and r[m].max() <= 30 and (best is None or area > best[1]):
                best = (m, area)
        if best is not None:
            return ndimage.binary_closing(ndimage.binary_fill_holes(best[0]), iterations=2), True
    return r <= 9.0, False


def analyse(a: np.ndarray) -> dict:
    """Zone statistics for one NAIP stack (bands R, G, B, NIR in 0–255). Pure; unit-tested."""
    red, green, blue, nir = a[0], a[1], a[2], a[3]
    with np.errstate(divide="ignore", invalid="ignore"):
        ndvi = np.where(nir + red > 0, (nir - red) / (nir + red), 0)
    brightness = (red + green + blue) / 3
    veg = ndvi > 0.15
    shadow = brightness < 35
    # Not a roof: green plants, deep shadow, or dry grass/soil (bright in near-infrared).
    not_roof = veg | (nir / np.maximum(brightness, 1) >= 1.25)
    house, detected = footprint(not_roof, np.stack([red, green, blue]), shadow & ~veg)
    dist = ndimage.distance_transform_edt(~house) * GRID
    canopy = veg & (brightness < 95) & (ndvi > 0.2)     # dark, dense green: shrubs and trees
    out = {"house_detected": detected, "house_area_m2": round(float(house.sum() * GRID * GRID)),
           "house_mask": house, "veg_mask": veg, "canopy_mask": canopy, "dist": dist}
    for key, _, lo, hi in ZONES:
        ring = (dist > lo) & (dist <= hi) & (a.sum(axis=0) > 0)
        out[key] = {"vegetation": round(float(veg[ring].mean()), 3) if ring.any() else None,
                    "dense": round(float(canopy[ring].mean()), 3) if ring.any() else None,
                    "area_m2": round(float(ring.sum() * GRID * GRID))}
    return out


def _png(a: np.ndarray, z: dict) -> str:
    rgb = np.clip(np.dstack([a[0], a[1], a[2]]) * 1.15, 0, 255).astype("uint8")
    im = Image.fromarray(rgb).convert("RGBA")
    ov = np.zeros((*a.shape[1:], 4), "uint8")
    ov[z["veg_mask"] & (z["dist"] <= 30 * FT)] = (255, 90, 30, 110)
    ov[z["canopy_mask"] & (z["dist"] <= 30 * FT)] = (255, 40, 0, 170)
    ov[z["house_mask"]] = (255, 255, 255, 70)
    im = Image.alpha_composite(im, Image.fromarray(ov))
    # zone outlines: pixels where distance crosses each boundary
    d = z["dist"]
    edge = np.zeros(d.shape, bool)
    for _, _, _, hi in ZONES:
        b = d <= hi
        edge |= b & ~ndimage.binary_erosion(b)
    line = np.zeros((*d.shape, 4), "uint8")
    line[edge] = (255, 255, 255, 230)
    im = Image.alpha_composite(im, Image.fromarray(line)).resize((480, 480), Image.LANCZOS)
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def defensible_space(p: Place) -> Finding:
    f = Finding(id="wildfire-zones", peril="wildfire", title="Defensible space around the house",
                source="USDA NAIP aerial imagery (0.3–1 m, near-infrared) via Microsoft Planetary Computer")
    scenes = _scenes(p)
    f.provenance.append({"name": "Planetary Computer STAC — naip", "url": STAC, "retrieved_at": now_iso(),
                         "scenes": [s["id"] for s in scenes[:3]]})
    if not scenes:
        f.status, f.headline = "unavailable", "No NAIP aerial imagery covers this location."
        return f
    token = get_json(TOKEN, cache=False)["token"]
    latest = scenes[0]
    a = _read(latest, p, token)
    if (a.sum(axis=0) > 0).mean() < 0.8:
        f.status, f.headline = "unavailable", "The aerial image does not fully cover this house."
        return f
    z = analyse(a)
    when = latest["properties"]["datetime"][:10]
    gsd = latest["properties"].get("gsd")
    prev = None
    for s in scenes[1:]:
        if int(when[:4]) - int(s["properties"]["datetime"][:4]) >= 2:
            try:
                pa = _read(s, p, token)
                if (pa.sum(axis=0) > 0).mean() >= 0.8:
                    # measure the earlier image against the same house outline and zones
                    pz = analyse(pa)
                    prev = (s["properties"]["datetime"][:10], pz)
            except Exception:
                prev = None
            break
    z1, z2, z0 = z["zone1"], z["zone2"], z["zone0"]
    f.metrics = {"image_date": when, "resolution_m": gsd, "house_outline": "detected" if z["house_detected"]
                 else "assumed (9 m circle)", "house_area_m2": z["house_area_m2"]}
    for key, label, _, _ in ZONES:
        f.metrics[f"{key}_vegetation"] = z[key]["vegetation"]
        f.metrics[f"{key}_dense_vegetation"] = z[key]["dense"]
    if prev:
        f.metrics["earlier_image_date"] = prev[0]
        for key, _, _, _ in ZONES:
            f.metrics[f"{key}_vegetation_earlier"] = prev[1][key]["vegetation"]
    # Ember-resistant Zone 0 and lean Zone 1 matter most to whether a house survives.
    score = 0.5 * (z0["vegetation"] or 0) + 0.35 * (z1["dense"] or 0) * 1.5 + 0.15 * (z2["dense"] or 0)
    f.level = level_from(score, [0.08, 0.18, 0.3, 0.45])
    f.headline = (f"Green vegetation covers {z0['vegetation']:.0%} of the 0–5 ft zone, {z1['vegetation']:.0%} of "
                  f"5–30 ft ({z1['dense']:.0%} dense shrubs/trees) and {z2['vegetation']:.0%} of 30–100 ft "
                  f"(aerial image {when}).")
    if prev:
        d1 = (z1["vegetation"] or 0) - (prev[1]["zone1"]["vegetation"] or 0)
        f.headline += f" 5–30 ft zone {'+' if d1 >= 0 else '−'}{abs(d1):.0%} since {prev[0][:4]}."
    f.detail = ("Inspection programs (IBHS Wildfire Prepared Home, California's Safer from Wildfires) start here: "
                "a bare 0–5 ft strip and thinned vegetation out to 30 ft. Aerial imagery sees green plants; dry grass, "
                "wood mulch and anything under the eaves need a photo or an inspection.")
    if not z["house_detected"]:
        f.detail += " The house outline could not be found under the pin, so a 9 m radius was assumed."
    f.images = [{"label": f"Aerial image {when} · rings at 5, 30 and 100 ft · orange = vegetation within 30 ft",
                 "src": _png(a, z)}]
    f.provenance.append({"name": "NAIP scene", "scene_id": latest["id"], "datetime": latest["properties"]["datetime"]})
    if prev:
        f.provenance.append({"name": "NAIP scene (earlier)", "datetime": prev[0]})
    return f


def _blobs(a: np.ndarray) -> list[dict]:
    """House-like objects in a NAIP window: compact, non-vegetated, 50–1200 m², not road-shaped."""
    red, green, blue, nir = a[0], a[1], a[2], a[3]
    with np.errstate(divide="ignore", invalid="ignore"):
        ndvi = np.where(nir + red > 0, (nir - red) / (nir + red), 0)
    bright = (red + green + blue) / 3
    # Dry grass and bare soil also have low NDVI but stay bright in the near-infrared; roofs don't.
    nir_ratio = np.where(bright > 0, nir / np.maximum(bright, 1), 0)
    hard = (ndvi < 0.12) & (bright > 35) & (nir_ratio < 1.25) & (a.sum(axis=0) > 0)
    hard = ndimage.binary_opening(hard, structure=np.ones((5, 5)))  # cut driveways and paths (≈2.5 m)
    lab, n = ndimage.label(hard)
    out = []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        m = lab[sl] == i
        area = m.sum() * GRID * GRID
        if not 50 <= area <= 1200:
            continue
        if sl[0].start == 0 or sl[1].start == 0 or sl[0].stop >= lab.shape[0] or sl[1].stop >= lab.shape[1]:
            continue                                  # cut off by the window: can't judge its shape
        ys, xs = np.nonzero(m)
        cov = np.cov(np.vstack([ys, xs]))
        ev = np.sort(np.linalg.eigvalsh(cov))
        if ev[0] <= 0 or ev[1] / ev[0] > 6:          # elongated: road or driveway
            continue
        fill = m.sum() / m.size
        if fill < 0.35:                               # ragged: parking lot edge, bare ground
            continue
        cy, cx = ys.mean() + sl[0].start, xs.mean() + sl[1].start
        # Pixel texture: roofs are uniform planes; dirt lots and rock are mottled.
        vals = bright[sl][m]
        out.append({"cy": cy, "cx": cx, "area_m2": float(area), "texture": float(vals.std() / max(vals.mean(), 1))})
    return out


def snap_to_house(lat: float, lon: float) -> dict:
    """Move a street-centreline geocode onto the nearest roof. Returns the point and how sure we are."""
    global HALF
    p = Place(lat, lon)
    scenes = _scenes(p)
    if not scenes:
        return {"lat": lat, "lon": lon, "snapped": False, "reason": "no aerial imagery"}
    old, HALF = HALF, 60.0
    try:
        a = _read(scenes[0], p, get_json(TOKEN, cache=False)["token"])
    finally:
        HALF = old
    n = a.shape[1]
    c = (n - 1) / 2
    best = None
    for b in _blobs(a):
        d = math.hypot(b["cy"] - c, b["cx"] - c) * GRID
        if d > 40:
            continue
        # nearer is better, but a house-sized, evenly-toned roof beats a small patch a few metres closer
        score = d - 0.025 * min(b["area_m2"], 600) + 40 * b["texture"]
        if best is None or score < best[0]:
            best = (score, b, d)
    if best is None:
        return {"lat": lat, "lon": lon, "snapped": False, "reason": "no house-shaped roof found within 40 m"}
    _, b, d = best
    dy, dx = (c - b["cy"]) * GRID, (b["cx"] - c) * GRID      # image rows grow southwards
    return {"lat": round(lat + dy / 111_320, 7),
            "lon": round(lon + dx / (111_320 * math.cos(math.radians(lat))), 7),
            "snapped": True, "moved_m": round(d, 1), "roof_area_m2": round(b["area_m2"])}


def aerial(lat: float, lon: float, half: float = 60.0) -> tuple[bytes, list[float], str] | None:
    """A true-colour NAIP crop for placing the pin: (jpeg, [west, south, east, north], date)."""
    global HALF
    p = Place(lat, lon)
    scenes = _scenes(p)
    if not scenes:
        return None
    old, HALF = HALF, half
    try:
        a = _read(scenes[0], p, get_json(TOKEN, cache=False)["token"])
    finally:
        HALF = old
    im = Image.fromarray(np.clip(np.dstack(a[:3]) * 1.1, 0, 255).astype("uint8"))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    dlat, dlon = half / 111_320, half / (111_320 * math.cos(math.radians(lat)))
    return buf.getvalue(), [lon - dlon, lat - dlat, lon + dlon, lat + dlat], scenes[0]["properties"]["datetime"][:10]
