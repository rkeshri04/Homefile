"""HTTP API + web app.

POST /api/locate   {query}            → address candidates, the best one snapped onto its roof
GET  /api/aerial?lat&lon              → aerial photo around a point (for placing the pin)
POST /api/report   {lat, lon, address} → NDJSON: progress per source, then the sealed home file
GET  /api/file/{id}                   → a stored home file
POST /api/check-seal                  → verify a downloaded home file
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Iterator

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, engine, geo
from .sources import imagery

WEB = Path(__file__).resolve().parent.parent / "web"
logger = logging.getLogger(__name__)
app = FastAPI(title="Homefile", version=__version__)


class LocateRequest(BaseModel):
    query: str = Field(..., min_length=3, max_length=300)


class ReportRequest(BaseModel):
    lat: float = Field(..., ge=17, le=72)
    lon: float = Field(..., ge=-180, le=-60)
    address: str = Field("", max_length=300)


@app.post("/api/locate")
def locate(req: LocateRequest) -> dict[str, Any]:
    hits = geo.search(req.query)
    if not hits:
        raise HTTPException(404, "We couldn't find that address. Try adding the city and state, or paste 'lat, lon'.")
    best = hits[0]
    snap = {"lat": best["lat"], "lon": best["lon"], "snapped": False}
    try:
        snap = imagery.snap_to_house(best["lat"], best["lon"])
    except Exception:
        pass
    return {"candidates": hits, "best": best, "pin": snap}


@app.get("/api/aerial")
def aerial(lat: float = Query(..., ge=17, le=72), lon: float = Query(..., ge=-180, le=-60)) -> Response:
    try:
        r = imagery.aerial(lat, lon)
    except Exception:
        r = None
    if not r:
        raise HTTPException(404, "No aerial imagery here")
    jpg, bounds, when = r
    return Response(jpg, media_type="image/jpeg", headers={
        "X-Bounds": ",".join(f"{v:.7f}" for v in bounds), "X-Image-Date": when,
        "Access-Control-Expose-Headers": "X-Bounds, X-Image-Date", "Cache-Control": "max-age=86400"})


@app.post("/api/report")
def report(req: ReportRequest) -> StreamingResponse:
    try:
        place = geo.place_at(req.lat, req.lon, req.address)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception:
        raise HTTPException(502, "The census lookup is not responding. Please try again in a minute.")

    def stream() -> Iterator[str]:
        yield json.dumps({"type": "start", "place": place.to_dict(), "tasks": engine.task_names()}) + "\n"
        found = []
        for name, fs in engine.gather(place):
            found += fs
            yield json.dumps({"type": "progress", "task": name,
                              "ok": all(f.status == "ok" for f in fs)}) + "\n"
        try:
            d = engine.assemble(place, found)
            engine.save(d)
        except Exception:
            logger.exception("Could not assemble or save the home file")
            yield json.dumps({"type": "error", "message":
                              "Homefile couldn't finish the report. Check Vercel Function Logs and confirm Blob storage is connected."}) + "\n"
            return
        yield json.dumps({"type": "file", "file": d}) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


@app.get("/api/file/{fid}")
def get_file(fid: str) -> dict[str, Any]:
    d = engine.load(fid)
    if not d:
        raise HTTPException(404, "No such home file")
    return d


@app.post("/api/check-seal")
def check_seal(d: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return engine.check_seal(d)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


app.mount("/", StaticFiles(directory=WEB), name="web")
