"""Run every source in parallel, rank what matters, and assemble a sealed home file."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Iterator

from . import __version__
from .models import LEVELS, Finding, Place
from .net import now_iso
from .playbook import actions, rights
from .sources import flood, hazards, imagery, wildfire

STORE = Path(__file__).resolve().parent.parent / "data" / "files"
_BLOB_CREDENTIALS = ("BLOB_STORE_ID", "BLOB_READ_WRITE_TOKEN", "VERCEL_BLOB_READ_WRITE_TOKEN")
PERILS = {"wildfire": "Wildfire", "flood": "Flood", "wind": "Wind & hail", "earthquake": "Earthquake",
          "heat": "Heat & drought", "winter": "Winter storms", "history": "Disaster history"}


def _tasks(p: Place) -> list[tuple[str, Callable[[], Finding | list[Finding]]]]:
    nri_box: dict = {}

    def nri_all():
        nri_box.update(hazards.nri(p) if p.tract else {})
        return hazards.nri_findings(p, nri_box) + [hazards.earthquake(p, nri_box)]

    return [
        ("Wildfire likelihood (USFS)", lambda: wildfire.usfs(p)),
        ("Defensible space (aerial imagery)", lambda: imagery.defensible_space(p)),
        ("Wildland nearby (ESA WorldCover)", lambda: wildfire.wildland(p)),
        ("Fire history (NIFC)", lambda: wildfire.history(p)),
        ("FEMA flood zone", lambda: flood.zone(p)),
        ("Flood claims in ZIP (NFIP)", lambda: flood.claims(p)),
        ("National Risk Index + USGS seismic", nri_all),
        ("Disaster declarations (FEMA)", lambda: hazards.disasters(p)),
    ]


def task_names() -> list[str]:
    return [n for n, _ in _tasks(Place(0, 0))]


def gather(p: Place) -> Iterator[tuple[str, list[Finding]]]:
    """Yield (task name, findings) as each source finishes; a failing source never sinks the file."""
    todo = _tasks(p)
    with ThreadPoolExecutor(max_workers=len(todo)) as ex:
        futs = {ex.submit(fn): name for name, fn in todo}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                r = fut.result()
                yield name, (r if isinstance(r, list) else [r])
            except Exception as e:
                why = "rate-limited, try again shortly" if "429" in str(e) else type(e).__name__
                yield name, [Finding(id="err-" + name.split(" (")[0].lower().replace(" ", "-"), peril="other",
                                     title=name, status="unavailable", headline=f"Not checked ({why}).")]


WILDFIRE_CONTEXT = ("wildfire-zones", "wildfire-wildland")


def wildfire_hazard(findings: list[Finding]) -> int:
    """How much wildfire hazard exists at all: the hazard models and the fire record, not garden vegetation."""
    lv = [f.level for f in findings if f.status == "ok" and f.level is not None
          and f.id in ("wildfire-usfs", "nri-wildfire")]
    hist = next((f for f in findings if f.id == "wildfire-history" and f.status == "ok"), None)
    base = max(lv) if lv else 0
    if hist and hist.level is not None and hist.level >= 3:
        base = max(base, min(hist.level, 3))
    return base


def contextualise(findings: list[Finding]) -> None:
    """Vegetation around a house only matters to insurers where wildfire can actually reach it."""
    base = wildfire_hazard(findings)
    for f in findings:
        if f.id in WILDFIRE_CONTEXT and f.status == "ok" and f.level is not None:
            f.metrics["raw_level"] = f.level
            if base <= 1:
                f.level = min(f.level, base)
                f.detail = ("Wildfire hazard here is low, so this barely affects insurance. " + f.detail).strip()
            elif base == 2:
                f.level = min(f.level, 3)


def summarise(findings: list[Finding]) -> dict[str, Any]:
    """Per-peril level = the worst well-supported finding; the overall picture = what an underwriter sees first."""
    perils: dict[str, dict] = {}
    for f in findings:
        if f.status != "ok" or f.level is None or f.peril not in PERILS or f.peril == "history":
            continue
        cur = perils.setdefault(f.peril, {"peril": f.peril, "label": PERILS[f.peril], "level": -1, "drivers": []})
        cur["level"] = max(cur["level"], f.level)
        if f.level >= 2:
            cur["drivers"].append(f.title)
    if "wildfire" in perils:
        base = wildfire_hazard(findings)
        ctx = max([f.level for f in findings if f.id in WILDFIRE_CONTEXT and f.status == "ok" and f.level is not None] + [0])
        # Poor surroundings raise a real hazard by one step; they never create one.
        perils["wildfire"]["level"] = min(4, base + (1 if base >= 2 and ctx >= 3 else 0))
    ranked = sorted(perils.values(), key=lambda x: -x["level"])
    for r in ranked:
        r["level_label"] = LEVELS[r["level"]]
    top = [r for r in ranked if r["level"] >= 3]
    if top:
        names = " and ".join(r["label"].lower() for r in top[:2])
        msg = (f"Insurers will focus on {names}. Expect these to drive price and availability; the actions below are "
               f"ordered by what most changes how this home looks to them.")
    elif any(r["level"] == 2 for r in ranked):
        msg = "No severe exposure, but some moderate risks an underwriter will note. Check the actions below."
    else:
        msg = "This home shows low exposure on every hazard checked."
    return {"perils": ranked, "message": msg}


def _canonical(o: Any) -> bytes:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def seal(d: dict) -> dict:
    hashes = {f["id"]: hashlib.sha256(_canonical(f)).hexdigest() for f in d["findings"]}
    body = {k: d[k] for k in ("place", "summary", "actions", "generated_at", "engine")}
    d["seal"] = {"algorithm": "sha256", "findings": hashes,
                 "fingerprint": hashlib.sha256(_canonical(body | {"findings": hashes})).hexdigest()}
    return d


def check_seal(d: dict) -> dict:
    try:
        fresh = seal({k: v for k, v in d.items() if k != "seal"})["seal"]
    except (KeyError, TypeError):
        return {"valid": False, "reason": "Not a complete Homefile."}
    old = d.get("seal") or {}
    bad = [k for k, h in fresh["findings"].items() if old.get("findings", {}).get(k) != h]
    ok = old.get("fingerprint") == fresh["fingerprint"] and not bad
    return {"valid": ok, "fingerprint": fresh["fingerprint"], "altered": bad,
            "reason": "Intact." if ok else "Contents do not match the fingerprint."}


def assemble(p: Place, findings: list[Finding]) -> dict[str, Any]:
    contextualise(findings)
    order = list(PERILS)
    findings.sort(key=lambda f: (f.status != "ok", order.index(f.peril) if f.peril in order else 99,
                                 -(f.level if f.level is not None else -1)))
    d = {"id": secrets.token_urlsafe(8), "generated_at": now_iso(),
         "engine": {"name": "homefile", "version": __version__},
         "place": p.to_dict(), "summary": summarise(findings), "actions": actions(findings, p.state),
         "rights": rights(p.state), "findings": [f.to_dict() for f in findings]}
    return seal(d)


def build(p: Place) -> dict[str, Any]:
    out: list[Finding] = []
    for _, fs in gather(p):
        out += fs
    return assemble(p, out)


def _use_vercel_blob() -> bool:
    if any(os.getenv(name) for name in _BLOB_CREDENTIALS):
        return True
    if os.getenv("VERCEL") or os.getenv("VERCEL_ENV"):
        raise RuntimeError("Connect a Vercel Blob store to this project before saving home files.")
    return False


def _blob_path(fid: str) -> str:
    return f"homefile/files/{fid}.json"


def save(d: dict) -> None:
    if _use_vercel_blob():
        from vercel.blob import sync as blob

        blob.put_blob(_blob_path(d["id"]), json.dumps(d).encode("utf-8"),
                      access="private", content_type="application/json")
        return
    STORE.mkdir(parents=True, exist_ok=True)
    (STORE / f"{d['id']}.json").write_text(json.dumps(d))


def load(fid: str) -> dict | None:
    if not fid.replace("-", "").replace("_", "").isalnum():
        return None
    if _use_vercel_blob():
        from vercel.blob import sync as blob

        try:
            return json.loads(blob.get_blob(_blob_path(fid), access="private").body)
        except blob.BlobNotFoundError:
            return None
    p = STORE / f"{fid}.json"
    return json.loads(p.read_text()) if p.exists() else None
