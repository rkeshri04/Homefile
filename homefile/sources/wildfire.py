"""Wildfire: USFS Wildfire Risk to Communities rasters, wildland cover nearby, and the fire record."""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from ..models import Finding, Place, level_from
from ..net import get_json, now_iso

IIPP = "https://imagery.geoplatform.gov/iipp/rest/services/Fire_Aviation"
LAYERS = {  # service → (key, scale to natural units)
    "USFS_EDW_RMRS_WRC_BurnProbability": ("burn_probability", 1e-4),
    "USFS_EDW_RMRS_WRC_ConditionalFlameLength": ("flame_length_ft", 1.0),
    "USFS_EDW_RMRS_WRC_FlameLengthExceedProb4ft": ("p_flame_over_4ft", 1e-3),
    "USFS_EDW_RMRS_WRC_ExposureType": ("exposure", 1e-3),
}
PERIMETERS = ("https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/"
              "InterAgencyFirePerimeterHistory_All_Years_View/FeatureServer/0/query")


def _pixel(service: str, lat: float, lon: float) -> float | None:
    geom = f'{{"x":{lon},"y":{lat},"spatialReference":{{"wkid":4326}}}}'
    d = get_json(f"{IIPP}/{service}/ImageServer/identify", {
        "geometry": geom, "geometryType": "esriGeometryPoint", "returnGeometry": "false",
        "returnCatalogItems": "false", "renderingRule": '{"rasterFunction":"None"}', "f": "json"})
    v = d.get("value")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _neighbourhood(lat: float, lon: float, service: str, r_m: float = 150) -> list[float]:
    """Sample a 3×3 grid around the house: burn probability is smeared into towns, so look at the edge too."""
    dlat, dlon = r_m / 111_320, r_m / (111_320 * math.cos(math.radians(lat)))
    pts = [(lat + i * dlat, lon + j * dlon) for i in (-1, 0, 1) for j in (-1, 0, 1)]
    with ThreadPoolExecutor(max_workers=9) as ex:
        return [v for v in ex.map(lambda p: _pixel(service, *p), pts) if v is not None]


def usfs(p: Place) -> Finding:
    f = Finding(id="wildfire-usfs", peril="wildfire", title="Wildfire likelihood and intensity",
                source="USDA Forest Service — Wildfire Risk to Communities (FSim, 30 m)")
    with ThreadPoolExecutor(max_workers=4) as ex:
        raw = dict(zip(LAYERS, ex.map(lambda s: _pixel(s, p.lat, p.lon), LAYERS)))
    vals = {LAYERS[s][0]: (None if v is None else v * LAYERS[s][1]) for s, v in raw.items()}
    near = [v * 1e-4 for v in _neighbourhood(p.lat, p.lon, "USFS_EDW_RMRS_WRC_BurnProbability")]
    bp = vals["burn_probability"]
    f.provenance.append({"name": "USFS Wildfire Risk to Communities image services (IIPP)", "url": IIPP,
                         "layers": list(LAYERS), "retrieved_at": now_iso()})
    if bp is None:
        f.status, f.headline = "unavailable", "No USFS wildfire data at this point."
        return f
    bp_max = max([bp] + near)
    fl = vals["flame_length_ft"] or 0.0
    exp = vals["exposure"]
    f.metrics = {"annual_burn_probability": round(bp, 5), "max_burn_probability_within_150m": round(bp_max, 5),
                 "flame_length_ft_if_fire": round(fl, 1),
                 "p_flame_over_4ft": None if vals["p_flame_over_4ft"] is None else round(vals["p_flame_over_4ft"], 2),
                 "exposure": None if exp is None else round(exp, 2)}
    # Annual burn probability classes. 1% a year is about a 26% chance over a 30-year mortgage.
    level = level_from(bp_max, [0.0001, 0.0005, 0.002, 0.006])
    if fl >= 8 and level < 4:
        level += 1
    if exp == 0 and bp_max < 0.001:
        level = min(level, 1)
    f.level = level
    one_in = f"about 1 in {round(1 / bp_max):,} each year" if bp_max > 0 else "negligible"
    over30 = 1 - (1 - bp_max) ** 30
    exp_txt = ("The home sits in or against burnable vegetation (direct exposure)." if exp and exp >= 0.99 else
               "Embers or fire from nearby vegetation could reach the home (indirect exposure)." if exp and exp > 0 else
               "USFS does not map this spot as exposed to wildland fire." if exp == 0 else "")
    f.headline = (f"Modelled chance wildfire reaches this area: {one_in} ({over30:.0%} over 30 years)."
                  + (f" Typical flame length if it burns: {fl:.0f} ft." if fl else ""))
    f.detail = (exp_txt + " Insurers' wildfire scores (e.g. Verisk FireLine, Zesty, CoreLogic) are built on the same "
                "kinds of inputs: fuel, slope, burn likelihood and what surrounds the house.").strip()
    return f


def history(p: Place) -> Finding:
    f = Finding(id="wildfire-history", peril="wildfire", title="Fires recorded near this home",
                source="National Interagency Fire Center — fire perimeter history (all years)")
    out: dict[str, list] = {}
    for label, dist in (("inside", 0), ("1mi", 1609), ("5mi", 8047)):
        q = {"where": "1=1", "geometry": f"{p.lon},{p.lat}", "geometryType": "esriGeometryPoint", "inSR": 4326,
             "spatialRel": "esriSpatialRelIntersects", "outFields": "INCIDENT,FIRE_YEAR,GIS_ACRES",
             "returnGeometry": "false", "orderByFields": "FIRE_YEAR DESC", "f": "json"}
        if dist:
            q |= {"distance": dist, "units": "esriSRUnit_Meter"}
        feats = get_json(PERIMETERS, q).get("features", [])
        seen, rows = set(), []
        for x in feats:
            a = x["attributes"]
            try:
                yr = int(str(a.get("FIRE_YEAR") or "0")[:4])
            except ValueError:
                yr = 0
            name = (a.get("INCIDENT") or "Unnamed").strip().title()
            if (name.lower(), yr) in seen or yr < 1950:
                continue
            seen.add((name.lower(), yr))
            rows.append({"name": name, "year": yr, "acres": round(a.get("GIS_ACRES") or 0)})
        out[label] = rows
    f.provenance.append({"name": "NIFC InterAgency Fire Perimeter History", "url": PERIMETERS,
                         "retrieved_at": now_iso()})
    inside, mi1, mi5 = out["inside"], out["1mi"], out["5mi"]
    recent5 = [r for r in mi5 if r["year"] >= 2000]
    f.metrics = {"fires_containing_home": inside[:5], "fires_within_1_mile": len(mi1),
                 "fires_within_5_miles": len(mi5), "fires_within_5_miles_since_2000": len(recent5),
                 "largest_nearby": max(mi5, key=lambda r: r["acres"]) if mi5 else None,
                 "recent": mi5[:6]}
    if inside:
        r = inside[0]
        f.level = 4 if r["year"] >= 1990 else 3
        f.headline = (f"This address lies inside the perimeter of the {r['name']} fire ({r['year']}, "
                      f"{r['acres']:,} acres)" + (f" and {len(inside) - 1} other recorded fire(s)." if len(inside) > 1 else "."))
    elif mi1:
        f.level = 3
        r = mi1[0]
        f.headline = f"{len(mi1)} recorded fire(s) within 1 mile, most recently {r['name']} ({r['year']})."
    elif mi5:
        f.level = 2 if len(recent5) >= 2 else 1
        f.headline = f"{len(mi5)} recorded fire(s) within 5 miles ({len(recent5)} since 2000), none within 1 mile."
    else:
        f.level = 0
        f.headline = "No recorded wildfire perimeter within 5 miles."
    f.detail = ("Underwriters look at nearby fire history, and many withdrew from ZIP codes after large fires. "
                "A recent burn can also mean less fuel nearby for several years.")
    return f


WORLDCOVER = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{}_Map.tif"
WILDLAND = (10, 20, 30, 90, 95)  # tree, shrub, grassland, herbaceous wetland, mangrove


def wildland(p: Place) -> Finding:
    """Share of land around the home that is wildland vegetation (ESA WorldCover 10 m)."""
    import rasterio
    from rasterio.windows import from_bounds

    from .imagery import GDAL_ENV
    f = Finding(id="wildfire-wildland", peril="wildfire", title="Wildland vegetation around the home",
                source="ESA WorldCover 2021 (Sentinel-1 + Sentinel-2, 10 m land cover)")
    lat0, lon0 = math.floor(p.lat / 3) * 3, math.floor(p.lon / 3) * 3
    tile = f"{'N' if lat0 >= 0 else 'S'}{abs(lat0):02d}{'E' if lon0 >= 0 else 'W'}{abs(lon0):03d}"
    url = WORLDCOVER.format(tile)
    r = 1609.0
    dlat, dlon = r / 111_320, r / (111_320 * math.cos(math.radians(p.lat)))
    with rasterio.Env(**GDAL_ENV), rasterio.open(url) as ds:
        win = from_bounds(p.lon - dlon, p.lat - dlat, p.lon + dlon, p.lat + dlat, transform=ds.transform)
        a = ds.read(1, window=win, boundless=True, fill_value=0)
    ny, nx = a.shape
    yy, xx = np.mgrid[0:ny, 0:nx]
    dist = np.hypot((yy - ny / 2) / ny * 2 * r, (xx - nx / 2) / nx * 2 * r)
    wild = np.isin(a, WILDLAND)
    def share(rad):
        m = (dist <= rad) & (a > 0)
        return float(wild[m].mean()) if m.any() else float("nan")
    s200, s800, s1600 = share(200), share(800), share(1609)
    trees = float((a[dist <= 800] == 10).mean())
    wd = dist[wild]
    big = float(np.percentile(wd, 2)) if wd.size > 50 else float("nan")
    f.metrics = {"wildland_within_200m": round(s200, 3), "wildland_within_half_mile": round(s800, 3),
                 "wildland_within_1_mile": round(s1600, 3), "tree_cover_within_half_mile": round(trees, 3),
                 "approx_distance_to_wildland_m": None if math.isnan(big) else round(big)}
    f.provenance.append({"name": "ESA WorldCover v200 (2021)", "url": url, "retrieved_at": now_iso()})
    f.level = level_from(s800, [0.1, 0.25, 0.45, 0.65])
    f.headline = (f"{s800:.0%} of the land within half a mile is forest, shrub or grassland "
                  f"({s200:.0%} within 200 m).")
    f.detail = ("This is the wildland–urban interface test: homes bordering continuous wildland are what insurers "
                "non-renew first. Lawns and parks can count as grassland here, so treat it as an upper bound.")
    return f
