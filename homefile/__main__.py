"""python -m homefile report "5975 Clark Rd, Paradise, CA 95969"   |   python -m homefile serve"""
from __future__ import annotations

import argparse
import json
import sys

from . import engine, geo


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="homefile")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report", help="build a home file for an address or 'lat, lon'")
    r.add_argument("address")
    r.add_argument("--json", action="store_true")
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        import uvicorn
        uvicorn.run("homefile.server:app", host=a.host, port=a.port)
        return 0
    hits = geo.search(a.address)
    if not hits:
        print("error: address not found", file=sys.stderr)
        return 2
    h = hits[0]
    d = engine.build(geo.place_at(h["lat"], h["lon"], h["label"]))
    engine.save(d)
    if a.json:
        print(json.dumps(d))
        return 0
    print(f"\n  {d['place']['address']}  ({d['place']['lat']}, {d['place']['lon']}) tract {d['place']['tract']}\n")
    print("  " + d["summary"]["message"] + "\n")
    for p in d["summary"]["perils"]:
        print(f"    {p['label']:<16} {p['level_label']}")
    print()
    for f in d["findings"]:
        print(f"  [{f['level_label']:>12}] {f['title']}\n{'':17}{f['headline']}")
    print("\n  Actions:")
    for x in d["actions"]:
        print(f"   {x['priority']}. {x['title']} — because: {x['because']}")
    print(f"\n  fingerprint {d['seal']['fingerprint']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
