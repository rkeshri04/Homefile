"""Address → coordinates and the census geographies every other source keys on."""
from __future__ import annotations

import re

from .models import Place
from .net import SourceError, get_json

CENSUS = "https://geocoding.geo.census.gov/geocoder"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
STATES = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT", "10": "DE", "11": "DC",
    "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY",
    "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT",
    "31": "NE", "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH",
    "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD", "47": "TN", "48": "TX", "49": "UT",
    "50": "VT", "51": "VA", "53": "WA", "54": "WV", "55": "WI", "56": "WY", "72": "PR",
}
COORDS = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def search(query: str) -> list[dict]:
    """Up to 5 candidate locations for an address (US only)."""
    m = COORDS.match(query)
    if m:
        return [{"label": f"{float(m.group(1)):.5f}, {float(m.group(2)):.5f}",
                 "lat": float(m.group(1)), "lon": float(m.group(2))}]
    out = []
    try:
        res = get_json(f"{CENSUS}/locations/onelineaddress",
                       {"address": query, "benchmark": "Public_AR_Current", "format": "json"})
        for a in res["result"]["addressMatches"][:5]:
            out.append({"label": a["matchedAddress"], "lat": a["coordinates"]["y"], "lon": a["coordinates"]["x"],
                        "precision": "address"})
    except (SourceError, KeyError):
        pass
    if not out:  # partial addresses, place names, rural routes
        try:
            res = get_json(NOMINATIM, {"q": query, "format": "json", "limit": 5, "countrycodes": "us,pr",
                                       "accept-language": "en"})
            out = [{"label": r["display_name"], "lat": float(r["lat"]), "lon": float(r["lon"]),
                    "precision": r.get("addresstype") or r.get("type", "")} for r in res]
        except SourceError:
            pass
    return out


def place_at(lat: float, lon: float, address: str = "") -> Place:
    """Census geographies for a point. Raises ValueError outside the US."""
    res = get_json(f"{CENSUS}/geographies/coordinates", {
        "x": round(lon, 6), "y": round(lat, 6), "benchmark": "Public_AR_Current", "vintage": "Current_Current",
        "layers": "Census Tracts,Counties,States,2020 Census ZIP Code Tabulation Areas", "format": "json"})
    g = res["result"]["geographies"]
    tract = (g.get("Census Tracts") or [{}])[0]
    county = (g.get("Counties") or [{}])[0]
    zcta = (g.get("2020 Census ZIP Code Tabulation Areas") or [{}])[0]
    if not county:
        raise ValueError("That location is outside the United States; Homefile covers US homes only.")
    sf = county.get("STATE", "")
    return Place(lat=round(lat, 6), lon=round(lon, 6), address=address, state=STATES.get(sf, ""), state_fips=sf,
                 county=county.get("NAME", ""), county_fips=county.get("GEOID", ""), tract=tract.get("GEOID", ""),
                 zip=zcta.get("ZCTA5") or zcta.get("GEOID", "") or _zip_from(address))


def _zip_from(address: str) -> str:
    m = re.search(r"\b(\d{5})(?:-\d{4})?\b\s*$", address or "")
    return m.group(1) if m else ""
