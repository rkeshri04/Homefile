"""Flood: FEMA flood zone at the house and nearby, plus the flood insurance claims paid in the ZIP code."""
from __future__ import annotations

from collections import Counter

from ..models import Finding, Place
from ..net import get_json, now_iso

NFHL = "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer/28/query"
CLAIMS = "https://www.fema.gov/api/open/v3/NfipClaims"
SFHA = {"A", "AE", "AH", "AO", "AR", "A99", "V", "VE"}


def _zones(p: Place, dist_m: float = 0) -> list[dict]:
    q = {"geometry": f"{p.lon},{p.lat}", "geometryType": "esriGeometryPoint", "inSR": 4326,
         "spatialRel": "esriSpatialRelIntersects", "outFields": "FLD_ZONE,ZONE_SUBTY,SFHA_TF,STATIC_BFE",
         "returnGeometry": "false", "f": "json"}
    if dist_m:
        q |= {"distance": dist_m, "units": "esriSRUnit_Meter", "where": "SFHA_TF='T'"}
    return [x["attributes"] for x in get_json(NFHL, q).get("features", [])]


def zone(p: Place) -> Finding:
    f = Finding(id="flood-zone", peril="flood", title="FEMA flood zone",
                source="FEMA National Flood Hazard Layer (effective flood maps)")
    here = _zones(p)
    f.provenance.append({"name": "FEMA NFHL flood hazard zones (layer 28)", "url": NFHL, "retrieved_at": now_iso()})
    if not here:
        f.level, f.headline = None, "This area has no digital FEMA flood map (unmapped or paper maps only)."
        f.status = "unavailable"
        return f
    z = here[0]
    code = (z.get("FLD_ZONE") or "").strip()
    sub = (z.get("ZONE_SUBTY") or "").strip()
    bfe = z.get("STATIC_BFE")
    bfe = bfe if bfe and bfe > -9000 else None
    near100 = [] if code in SFHA else _zones(p, 100)
    near300 = [] if code in SFHA or near100 else _zones(p, 300)
    f.metrics = {"zone": code, "zone_subtype": sub or None, "special_flood_hazard_area": code in SFHA,
                 "base_flood_elevation_ft": bfe, "high_risk_zone_within_100m": bool(near100),
                 "high_risk_zone_within_300m": bool(near100 or near300)}
    if code.startswith("V"):
        f.level = 4
        f.headline = f"Zone {code}: coastal high-hazard area with wave action (1% annual flood chance or more)."
    elif code in SFHA:
        f.level = 3 if code not in ("A99", "AR") else 2
        f.headline = (f"Zone {code}: inside the Special Flood Hazard Area — at least a 1% chance of flooding each year "
                      f"(26% over a 30-year mortgage)." + (f" Base flood elevation {bfe:g} ft." if bfe else ""))
    elif "0.2 PCT" in sub.upper():
        f.level = 2
        f.headline = "Zone X (shaded): moderate risk — outside the 1% zone but inside the 0.2% (500-year) floodplain."
    elif near100:
        f.level = 2
        f.headline = f"Zone {code or 'X'}: minimal-risk zone, but a high-risk flood zone is within 100 m."
    elif near300:
        f.level = 1
        f.headline = f"Zone {code or 'X'}: minimal-risk zone; a high-risk flood zone is within 300 m."
    elif code == "D":
        f.level, f.headline = None, "Zone D: flood risk undetermined (not studied by FEMA)."
    else:
        f.level = 0
        f.headline = f"Zone {code or 'X'}: minimal flood risk on FEMA's maps."
    f.detail = ("Lenders require flood insurance in the Special Flood Hazard Area. Ordinary homeowners policies never "
                "cover flood, and FEMA maps miss a lot: a large share of flood claims come from outside high-risk zones.")
    return f


def claims(p: Place) -> Finding:
    f = Finding(id="flood-claims", peril="flood", title="Flood insurance claims paid in this ZIP code",
                source="FEMA OpenFEMA — NFIP redacted claims (1978–present)")
    if not p.zip:
        f.status, f.headline = "unavailable", "No ZIP code for this location."
        return f
    rows, skip = [], 0
    while True:
        d = get_json(CLAIMS, {"$filter": f"reportedZipCode eq '{p.zip}'", "$top": 10000, "$skip": skip,
                              "$select": "yearOfLoss,amountPaidOnBuildingClaim,amountPaidOnContentsClaim,ratedFloodZone"})
        batch = d.get("NfipClaims", [])
        rows += batch
        if len(batch) < 10000 or skip > 60000:
            break
        skip += 10000
    f.provenance.append({"name": "OpenFEMA NfipClaims v3", "url": CLAIMS, "zip": p.zip, "retrieved_at": now_iso()})
    paid = [r for r in rows if (r.get("amountPaidOnBuildingClaim") or 0) + (r.get("amountPaidOnContentsClaim") or 0) > 0]
    total = sum((r.get("amountPaidOnBuildingClaim") or 0) + (r.get("amountPaidOnContentsClaim") or 0) for r in paid)
    years = Counter(r["yearOfLoss"] for r in paid if r.get("yearOfLoss"))
    recent = sum(n for y, n in years.items() if y >= 2015)
    zoned = [r for r in paid if r.get("ratedFloodZone")]
    outside = [r for r in zoned if not str(r["ratedFloodZone"]).upper().startswith(("A", "V"))]
    share_out = len(outside) / len(zoned) if zoned else None
    worst = years.most_common(3)
    f.metrics = {"zip": p.zip, "paid_claims": len(paid), "total_paid_usd": round(total),
                 "paid_claims_since_2015": recent, "worst_years": [{"year": y, "claims": n} for y, n in worst],
                 "share_outside_high_risk_zones": None if share_out is None else round(share_out, 3)}
    since2000 = sum(n for y, n in years.items() if y >= 2000)
    f.metrics["paid_claims_since_2000"] = since2000
    # Recent claims say more about today's risk than a storm in 1983 does.
    f.level = 0 if since2000 < 3 else 1 if since2000 < 30 else 2 if since2000 < 200 else 3 if since2000 < 1000 else 4
    if not paid:
        f.headline = f"No paid flood insurance claims on record in ZIP {p.zip}."
    else:
        yrs = ", ".join(f"{y} ({n})" for y, n in worst)
        money = f"${total / 1e6:,.1f}M" if total >= 1e6 else f"${total:,.0f}"
        f.headline = (f"{len(paid):,} flood claim{'s' if len(paid) != 1 else ''} paid in ZIP {p.zip} ({money}), "
                      f"{recent:,} since 2015. " + (f"Worst years: {yrs}." if len(paid) > 1 else f"Year: {yrs}."))
        if share_out is not None and len(zoned) >= 20:
            f.headline += f" {share_out:.0%} were for buildings outside high-risk zones."
    f.detail = ("This is what actually flooded, not what the map predicts. ZIP-level only: FEMA does not publish "
                "claims by address.")
    return f
