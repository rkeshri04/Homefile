"""Everything else: FEMA National Risk Index (18 hazards per census tract), USGS seismic design values,
and the county's federal disaster declarations."""
from __future__ import annotations

from collections import Counter
from datetime import date

from ..models import Finding, Place, level_from
from ..net import get_json, now_iso

NRI = ("https://services.arcgis.com/XG15cJAlne2vxtgt/arcgis/rest/services/"
       "National_Risk_Index_Census_Tracts/FeatureServer/0/query")
NRI_HAZARDS = {  # code → (peril, label)
    "HRCN": ("wind", "Hurricane"), "TRND": ("wind", "Tornado"), "SWND": ("wind", "Strong wind"),
    "HAIL": ("wind", "Hail"), "IFLD": ("flood", "Inland flooding"), "CFLD": ("flood", "Coastal flooding"),
    "WFIR": ("wildfire", "Wildfire"), "ERQK": ("earthquake", "Earthquake"), "LNDS": ("earthquake", "Landslide"),
    "HWAV": ("heat", "Heat wave"), "DRGT": ("heat", "Drought"), "WNTW": ("winter", "Winter weather"),
    "CWAV": ("winter", "Cold wave"), "ISTM": ("winter", "Ice storm"), "LTNG": ("other", "Lightning"),
    "TSUN": ("flood", "Tsunami"), "VLCN": ("earthquake", "Volcanic activity"), "AVLN": ("winter", "Avalanche"),
}
RATING = {"Very Low": 0, "Relatively Low": 1, "Relatively Moderate": 2, "Relatively High": 3, "Very High": 4}
USGS = "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate"
DECL = "https://www.fema.gov/api/open/v2/DisasterDeclarationsSummaries"


def nri(p: Place) -> dict:
    """Raw NRI ratings for the tract: {code: {"rating": str, "level": int, "score": float}}."""
    fields = ["RISK_RATNG", "RISK_SCORE", "RESL_RATNG", "SOVI_RATNG"] + \
             [f"{c}_RISKR" for c in NRI_HAZARDS] + [f"{c}_RISKS" for c in NRI_HAZARDS]
    d = get_json(NRI, {"where": f"TRACTFIPS='{p.tract}'", "outFields": ",".join(fields), "f": "json"})
    feats = d.get("features", [])
    if not feats:
        return {}
    a = feats[0]["attributes"]
    out = {"_overall": {"rating": a.get("RISK_RATNG"), "score": a.get("RISK_SCORE"),
                        "resilience": a.get("RESL_RATNG"), "social_vulnerability": a.get("SOVI_RATNG")}}
    for c in NRI_HAZARDS:
        r = a.get(f"{c}_RISKR") or ""
        if r in RATING:
            out[c] = {"rating": r, "level": RATING[r], "score": a.get(f"{c}_RISKS")}
    return out


def nri_findings(p: Place, data: dict) -> list[Finding]:
    """One finding per peril group not covered better elsewhere (wind, heat, winter), plus the overall index."""
    src = "FEMA National Risk Index (census tract, expected annual losses vs. all US tracts)"
    prov = [{"name": "FEMA National Risk Index — census tracts", "url": NRI, "tract": p.tract,
             "retrieved_at": now_iso()}]
    out = []
    groups = {"wind": "Wind, hurricane, tornado and hail", "heat": "Heat and drought", "winter": "Winter storms"}
    for peril, title in groups.items():
        items = [(c, v) for c, v in data.items() if not c.startswith("_") and NRI_HAZARDS[c][0] == peril]
        if not items:
            continue
        items.sort(key=lambda t: -(t[1]["score"] or 0))
        top_c, top = items[0]
        f = Finding(id=f"nri-{peril}", peril=peril, title=title, source=src, provenance=prov,
                    level=top["level"])
        f.metrics = {NRI_HAZARDS[c][1]: f"{v['rating']} (score {v['score']:.0f}/100)" for c, v in items if v["score"]}
        notable = [f"{NRI_HAZARDS[c][1].lower()} ({v['rating'].replace('Relatively ', '').lower()})"
                   for c, v in items if v["level"] >= 2]
        f.headline = (f"Highest: {NRI_HAZARDS[top_c][1].lower()} — {top['rating'].lower()} for this neighbourhood "
                      f"compared with the rest of the US." + (f" Also elevated: {', '.join(notable[1:])}." if len(notable) > 1 else ""))
        f.detail = {"wind": "Wind and hail drive most homeowners claims nationally. Roof age, shape and covering are what "
                            "insurers price — and what discounts reward.",
                    "heat": "Heat and drought rarely trigger home claims directly but raise wildfire risk and can crack "
                            "foundations on clay soils.",
                    "winter": "Frozen pipes and ice dams are among the most common winter claims."}[peril]
        out.append(f)
    w = data.get("WFIR")
    if w:
        f = Finding(id="nri-wildfire", peril="wildfire", title="Wildfire risk for this neighbourhood (FEMA)",
                    source=src, provenance=prov, level=w["level"])
        f.metrics = {"rating": w["rating"], "score_vs_us_tracts": w["score"]}
        f.headline = (f"FEMA rates wildfire risk for this census tract {w['rating'].lower()} "
                      f"(score {w['score']:.0f} of 100 against all US tracts).")
        f.detail = "A second, independent model: expected annual wildfire losses across the whole neighbourhood."
        out.append(f)
    return out


def earthquake(p: Place, data: dict) -> Finding:
    f = Finding(id="earthquake", peril="earthquake", title="Earthquake shaking",
                source="USGS seismic design values (ASCE 7-22) + FEMA National Risk Index")
    d = get_json(USGS, {"latitude": round(p.lat, 4), "longitude": round(p.lon, 4), "riskCategory": "II",
                        "siteClass": "Default", "title": "homefile"})["response"]["data"]
    f.provenance.append({"name": "USGS Seismic Design Web Services (ASCE 7-22)", "url": USGS,
                         "retrieved_at": now_iso()})
    pga, sdc = d.get("pgam"), d.get("sdc")
    nri_eq = data.get("ERQK")
    f.metrics = {"peak_ground_acceleration_g": pga, "seismic_design_category": sdc,
                 "nri_earthquake": nri_eq["rating"] if nri_eq else None}
    # MCE peak ground acceleration bands (g); roughly: 0.1 barely damaging … 0.8 very strong shaking.
    f.level = level_from(pga, [0.1, 0.25, 0.5, 0.8]) if pga is not None else (nri_eq or {}).get("level")
    f.headline = (f"Building-code design shaking: {pga:.2f} g peak ground acceleration (seismic design category {sdc})."
                  if pga is not None else "No USGS design values for this point.")
    if (data.get("LNDS") or {}).get("level", 0) >= 2:
        f.headline += f" Landslide risk is {data['LNDS']['rating'].lower()} here."
    f.detail = ("Standard homeowners policies exclude earthquake. Older wood-frame homes on raised foundations are the "
                "most retrofit-sensitive.")
    return f


def disasters(p: Place) -> Finding:
    f = Finding(id="disasters", peril="history", title="Federal disaster declarations in this county",
                source="FEMA OpenFEMA — disaster declarations (since 2000)")
    st, co = p.county_fips[:2], p.county_fips[2:]
    d = get_json(DECL, {"$filter": f"fipsStateCode eq '{st}' and fipsCountyCode eq '{co}' and "
                                   f"incidentBeginDate ge '2000-01-01T00:00:00.000z'",
                        "$select": "disasterNumber,incidentType,declarationTitle,incidentBeginDate,declarationType",
                        "$orderby": "incidentBeginDate desc", "$top": 1000})
    f.provenance.append({"name": "OpenFEMA DisasterDeclarationsSummaries v2", "url": DECL,
                         "county_fips": p.county_fips, "retrieved_at": now_iso()})
    seen, rows = set(), []
    for r in d.get("DisasterDeclarationsSummaries", []):
        if r["disasterNumber"] in seen:
            continue
        seen.add(r["disasterNumber"])
        rows.append(r)
    major = [r for r in rows if r.get("declarationType") in ("DR", "EM") and r["incidentType"] != "Biological"]
    by_type = Counter(r["incidentType"] for r in major)
    since15 = [r for r in major if r["incidentBeginDate"][:4] >= "2015"]
    f.metrics = {"declarations_since_2000": len(major), "since_2015": len(since15),
                 "by_type": dict(by_type.most_common()),
                 "recent": [{"title": r["declarationTitle"].title(), "type": r["incidentType"],
                             "date": r["incidentBeginDate"][:10]} for r in major[:6]]}
    f.level = 0 if len(major) < 4 else 1 if len(major) < 8 else 2 if len(major) < 14 else 3 if len(major) < 22 else 4
    kinds = ", ".join(f"{k.lower()} ×{n}" for k, n in by_type.most_common(4))
    f.headline = (f"{len(major)} federal disaster or emergency declarations covered {p.county} since 2000"
                  + (f" ({kinds})." if kinds else "."))
    if major:
        r = major[0]
        f.headline += f" Most recent: {r['declarationTitle'].title()} ({r['incidentBeginDate'][:7]})."
    f.detail = "County-wide, so it signals regional exposure rather than this street's."
    return f
