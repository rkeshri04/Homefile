# Homefile

![Home](assets/home.png)

**See your home the way your insurer does — and what would change it.**

Type a US address. Homefile pulls a dozen public datasets for that exact house: wildfire models, flood maps,
flood-insurance claims, the federal National Risk Index, seismic design values, fire history and 30–60 cm
aerial imagery. It shows which risks an underwriter will focus on, measures the vegetation in the 0–5, 5–30
and 30–100 ft zones that wildfire inspections check, ranks the fixes that matter most, lists the discounts and
rights the owner has in their state, and produces a sealed file plus a draft letter to take to the insurer.

## Why

US homeowners insurance is in crisis. In 2026 non-renewals outnumbered new policies in 46 of California's 58
counties, Florida and Colorado homeowners face record premiums, and insurers increasingly drop whole areas based
on model scores the homeowner never sees. Colorado (HB25-1182, July 2026) now gives homeowners the right to see
and appeal their wildfire score; California requires mitigation discounts; Florida requires wind-mitigation
credits. Those rights are only useful if the homeowner knows what is driving their risk and can show evidence.
Meanwhile Zillow removed climate-risk scores from listings in December 2025, so buyers see less than before.

The data to answer "why is my home rated this way and what can I do?" is public but scattered across a dozen
agencies. Homefile puts it in one place and turns it into actions.

**Who it's for:** homeowners who were non-renewed or surcharged, buyers checking a house before an offer,
independent agents shopping a hard-to-place risk, and mitigation contractors who want to show before/after.

## What it checks

![Demo-1](assets/demo-1.png)![Demo-2](assets/demo-2.png)

| Source | What Homefile uses it for |
|---|---|
| USDA Forest Service — Wildfire Risk to Communities (30 m) | annual burn probability, flame length, exposure type |
| FEMA National Risk Index (census tract) | wildfire, hurricane, tornado, hail, heat, winter, landslide… vs. all US tracts |
| USDA NAIP aerial imagery (0.3–1 m, near-infrared) | roof outline + vegetation in the 0–5 / 5–30 / 30–100 ft zones, and change since the previous flight |
| ESA WorldCover (10 m) | how much wildland surrounds the home |
| NIFC fire perimeter history | was this address inside a past fire? |
| FEMA National Flood Hazard Layer | flood zone, base flood elevation, distance to high-risk zone |
| OpenFEMA NFIP claims | flood claims actually paid in the ZIP, and how many were outside high-risk zones |
| USGS seismic design maps (ASCE 7-22) | design ground shaking |
| OpenFEMA disaster declarations | the county's disaster record since 2000 |
| US Census geocoder | address, tract, county, ZIP |

Vegetation only raises wildfire risk where there is wildfire hazard to begin with; a leafy yard in Houston
doesn't make Houston a wildfire risk.

## Run it

```bash
pip install -r requirements.txt
```

```bash
python -m homefile serve
```

Open http://127.0.0.1:8000. Or in a terminal:

```bash
python -m homefile report "4450 Fourmile Canyon Dr, Boulder, CO 80302"
```

```bash
python -m pytest -q
```

## Deploy on Vercel

The root `pyproject.toml` points Vercel to the FastAPI app in `homefile/server.py`. Import the GitHub repository as a
Vercel project and deploy it with the default Python settings. Create a **private** Blob store from the project's
Storage tab and connect it to the project; Vercel supplies the credentials used to store and retrieve generated home
files. Source-response cache files use `/tmp` on Vercel and the local `data/cache` directory during development.
Without Blob credentials, the app uses local file storage for development and refuses to save files when running on
Vercel.

No API keys are needed. The hosts it calls are listed in the table above (plus `planetarycomputer.microsoft.com`,
`naipeuwest.blob.core.windows.net`, `imagery.geoplatform.gov`, `hazards.fema.gov`, `www.fema.gov`,
`services.arcgis.com`, `services3.arcgis.com`, `earthquake.usgs.gov`, `geocoding.geo.census.gov`,
`esa-worldcover.s3.eu-central-1.amazonaws.com`, `tile.openstreetmap.org`, `unpkg.com`).

## Layout

```
homefile/geo.py                 address → coordinates, tract, county, ZIP
homefile/sources/wildfire.py    USFS wildfire model, wildland cover, fire history
homefile/sources/imagery.py     NAIP roof finding, defensible-space zones, before/after
homefile/sources/flood.py       FEMA flood zone, NFIP claims by ZIP
homefile/sources/hazards.py     National Risk Index, USGS seismic, disaster declarations
homefile/engine.py              parallel fetch, wildfire context rule, summary, sealing
homefile/playbook.py            ranked actions, discounts, state-by-state rights
homefile/server.py              API (streaming report) + static web app
web/                            single-page app, no build step
```

## Known limits

- **It is not the insurer's score.** Insurers use proprietary models (Verisk, CoreLogic, Zesty, their own);
  Homefile uses the public data those models are built on. It explains and gives evidence; it can't promise a
  particular rating.
- **Roof finding is a starting guess.** Address lookups land on the street. Homefile snaps the pin to the
  nearest roof-like shape and asks the user to confirm. In tests it picked the right house in about 3 of 5
  cases and sometimes chose a road bend or dirt lot in wooded or hilly lots. Roofs with very different faces
  can be partly outlined.
- **Aerial imagery is 1–3 years old** and sees green plants, not dry grass, wood mulch, vents or roof
  material. Recent mitigation needs dated photos; the draft letter says so.
- **Flood claims are ZIP-level**: FEMA does not publish claims by address.
- **State rights are summarised from secondary sources** and change often; every section links to the regulator.
  California, Colorado, Oregon, Florida, Alabama and Texas have specific entries; other states get general advice.
- Thresholds that turn numbers into "low / high" are hand-set and have not been validated against insurer
  decisions.
- Information, not insurance or legal advice.

## Next

Parcel boundaries (so zones stop at the property line) · Microsoft building footprints instead of roof guessing
· roof age and material from imagery · upload of mitigation photos into the sealed file · re-check alerts when
new imagery or a state rule lands · an agent view that batches a book of policies.
