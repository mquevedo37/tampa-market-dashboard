#!/usr/bin/env python3
"""
Monthly auto-refresh script for Tampa Bay Market Saturation Dashboard.
Fetches all 7 OpenStreetMap Overpass categories across Hillsborough, Pinellas,
and Pasco counties, preserves existing tract geometry/population/median_income,
and falls back to existing category data if Overpass rate-limits a category.

Zero external dependencies (Python 3 standard library only).
"""

import datetime
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

COUNTY_CODES = {
    "hillsborough": "h",
    "pinellas": "pi",
    "pasco": "pa",
}

CATEGORIES = {
    "coffee": {
        "label": "Coffee & Cafes",
        "tags": [("amenity", "cafe"), ("shop", "coffee")],
    },
    "restaurants": {
        "label": "Restaurants",
        "tags": [("amenity", "restaurant")],
    },
    "fast_food": {
        "label": "Fast Food & Fast Casual",
        "tags": [("amenity", "fast_food")],
    },
    "gyms": {
        "label": "Gyms & Fitness",
        "tags": [
            ("leisure", "fitness_centre"),
            ("amenity", "gym"),
            ("leisure", "sports_centre"),
        ],
    },
    "grocery": {
        "label": "Grocery & Markets",
        "tags": [
            ("shop", "supermarket"),
            ("shop", "grocery"),
            ("shop", "convenience"),
        ],
    },
    "salons": {
        "label": "Barbers & Salons",
        "tags": [
            ("shop", "hairdresser"),
            ("shop", "beauty"),
            ("shop", "barber"),
        ],
    },
    "ice_cream": {
        "label": "Ice Cream Shops",
        "tags": [("amenity", "ice_cream"), ("shop", "ice_cream")],
    },
}

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.openstreetmap.ru/api/interpreter",
]
USER_AGENT = "tampa-market-dashboard-refresh/1.0 (https://github.com/mquevedo37/tampa-market-dashboard)"


def geom_bbox(geom):
    pts = []
    def collect(c):
        if isinstance(c, list) and c and isinstance(c[0], (int, float)):
            pts.append(c)
        elif isinstance(c, list):
            for x in c:
                collect(x)
    collect(geom.get("coordinates", []))
    return [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]


def point_in_ring(lon, lat, ring):
    inside, n, j = False, len(ring), len(ring) - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def point_in_geom(lon, lat, geom):
    gt, coords = geom.get("type"), geom.get("coordinates", [])
    if gt == "Polygon":
        return bool(coords) and point_in_ring(lon, lat, coords[0]) and not any(
            point_in_ring(lon, lat, h) for h in coords[1:]
        )
    if gt == "MultiPolygon":
        return any(
            poly and point_in_ring(lon, lat, poly[0]) and not any(
                point_in_ring(lon, lat, h) for h in poly[1:]
            )
            for poly in coords
        )
    return False


def build_query(tags, bbox):
    w, s, e, n = bbox
    bb = f"({s},{w},{n},{e})"
    clauses = []
    for k, v in tags:
        clauses.append(f'  node["{k}"="{v}"]{bb};')
        clauses.append(f'  way["{k}"="{v}"]{bb};')
    return "[out:json][timeout:60];\n(\n" + "\n".join(clauses) + "\n);\nout center tags;"


def fetch_overpass(tags, bbox, retries=2):
    data = urllib.parse.urlencode({"data": build_query(tags, bbox)}).encode("utf-8")
    last_err = None
    for attempt in range(1, retries + 1):
        for ep in OVERPASS_ENDPOINTS:
            req = urllib.request.Request(ep, data=data, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=75) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                seen, pois = set(), []
                for el in payload.get("elements", []):
                    eid = (el.get("type"), el.get("id"))
                    if eid in seen:
                        continue
                    seen.add(eid)
                    if "lat" in el and "lon" in el:
                        lon, lat = float(el["lon"]), float(el["lat"])
                    elif "center" in el:
                        lon, lat = float(el["center"]["lon"]), float(el["center"]["lat"])
                    else:
                        continue
                    tags_map = el.get("tags") or {}
                    name = (tags_map.get("name") or tags_map.get("brand") or "").strip()
                    pois.append((eid, lon, lat, name))
                return pois
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as err:
                last_err = err
                print(f"    Attempt {attempt} via {ep} failed: {err}")
                time.sleep(2.0)
        if attempt < retries:
            time.sleep(4.0)
    raise RuntimeError(f"All Overpass endpoints failed: {last_err}")


def nice_break(v):
    if v <= 0.15:
        return round(max(0.05, v), 2)
    if v <= 0.6:
        return round(round(v * 20) / 20, 2)
    if v <= 2.5:
        return round(round(v * 4) / 4, 2)
    if v <= 10:
        return round(round(v * 2) / 2, 1)
    return float(round(v))


def compute_breaks(scores):
    nz = sorted(v for v in scores if v > 0)
    if len(nz) < 6:
        return [0.25, 0.5, 1.0, 2.0]

    def pct(p):
        idx = (p / 100.0) * (len(nz) - 1)
        lo, hi = math.floor(idx), math.ceil(idx)
        return nz[lo] * (1 - (idx - lo)) + nz[hi] * (idx - lo)

    br = []
    for r in [pct(25), pct(50), pct(75), pct(92)]:
        b = nice_break(r)
        if br and b <= br[-1]:
            b = round(br[-1] + (0.1 if br[-1] < 1 else (0.5 if br[-1] < 5 else 1)), 2)
        br.append(b)
    return br


def bucket_counts(scores, br):
    c = [0, 0, 0, 0, 0, 0]
    for v in scores:
        if v == 0: c[0] += 1
        elif v < br[0]: c[1] += 1
        elif v < br[1]: c[2] += 1
        elif v < br[2]: c[3] += 1
        elif v < br[3]: c[4] += 1
        else: c[5] += 1
    return c


def rebuild_all_category(county_doc):
    feats = county_doc["geojson"]["features"]
    cats = county_doc["categories"]
    scores, total = [], 0
    data_map, names_out, unnamed_out = {}, {}, {}

    for f in feats:
        gid = str(f["properties"]["GEOID"])
        pop = float(f["properties"].get("population") or 0)
        c, nm, u = 0, set(), 0
        for k in CATEGORIES:
            cat = cats.get(k)
            if not cat:
                continue
            c += int((cat.get("data", {}).get(gid) or [0, 0])[0])
            nm.update(cat.get("names", {}).get(gid, []))
            u += int(cat.get("unnamed", {}).get(gid, 0))
        sc = round((c / pop) * 1000.0, 3) if pop > 0 else 0.0
        data_map[gid] = [c, sc]
        scores.append(sc)
        total += c
        if nm:
            names_out[gid] = sorted(nm, key=lambda x: x.lower())
        if u > 0:
            unnamed_out[gid] = u

    br = compute_breaks(scores)
    return {
        "label": "All",
        "breaks": br,
        "max": round(max(scores), 1) if scores else 0.0,
        "total": total,
        "counts": bucket_counts(scores, br),
        "data": data_map,
        "names": names_out,
        "unnamed": unnamed_out,
    }



INCOME_BASE = "https://services.arcgis.com/P3ePLMYs2RVChkJx/arcgis/rest/services/ACS_Median_Income_by_Race_and_Age_Selp_Emp_Boundaries/FeatureServer/2/query"
COUNTY_FIPS = {"hillsborough": "12057", "pinellas": "12103", "pasco": "12101"}


def fetch_county_income(prefix):
    out, offset = {}, 0
    while True:
        params = urllib.parse.urlencode({
            "where": f"GEOID LIKE '{prefix}%'",
            "outFields": "GEOID,B19049_001E",
            "returnGeometry": "false",
            "resultOffset": offset,
            "resultRecordCount": 50,
            "f": "json",
        })
        req = urllib.request.Request(f"{INCOME_BASE}?{params}", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        feats = data.get("features", [])
        if not feats:
            break
        for f in feats:
            attrs = f.get("attributes") or {}
            gid, val = str(attrs.get("GEOID", "")), attrs.get("B19049_001E")
            if val is not None and float(val) > 0:
                out[gid] = int(round(float(val)))
        if not data.get("exceededTransferLimit") and len(feats) < 50:
            break
        offset += len(feats)
    return out


def main():
    counties = {k: json.loads(Path(f"{k}.json").read_text(encoding="utf-8")) for k in COUNTY_CODES}
    pins_path = Path("pins.json")
    existing_pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else {}
    new_pins = {}

    all_lons = [x for d in counties.values() for x in (d["bbox"][0], d["bbox"][2])]
    all_lats = [y for d in counties.values() for y in (d["bbox"][1], d["bbox"][3])]
    combined_bbox = [min(all_lons), min(all_lats), max(all_lons), max(all_lats)]

    county_meta = {
        key: (counties[key]["geojson"]["features"], [geom_bbox(f["geometry"]) for f in counties[key]["geojson"]["features"]])
        for key in COUNTY_CODES
    }

    for cat_key, cfg in CATEGORIES.items():
        print(f"Fetching {cfg['label']} ({cat_key})...")
        try:
            pois = fetch_overpass(cfg["tags"], combined_bbox)
        except RuntimeError as err:
            print(f"  WARNING: keeping existing data for {cat_key} ({err})")
            if cat_key in existing_pins:
                new_pins[cat_key] = existing_pins[cat_key]
            continue

        cat_pins, seen_pins = [], set()
        per_c = {k: {str(f["properties"]["GEOID"]): 0 for f in county_meta[k][0]} for k in COUNTY_CODES}
        per_n = {k: {str(f["properties"]["GEOID"]): set() for f in county_meta[k][0]} for k in COUNTY_CODES}
        per_u = {k: {str(f["properties"]["GEOID"]): 0 for f in county_meta[k][0]} for k in COUNTY_CODES}

        for _eid, lon, lat, name in pois:
            matched_county = None
            for key, code in COUNTY_CODES.items():
                feats, bboxes = county_meta[key]
                for f, bb in zip(feats, bboxes):
                    if bb[0] <= lon <= bb[2] and bb[1] <= lat <= bb[3] and point_in_geom(lon, lat, f["geometry"]):
                        gid = str(f["properties"]["GEOID"])
                        per_c[key][gid] += 1
                        if name: per_n[key][gid].add(name)
                        else: per_u[key][gid] += 1
                        pk = (round(lat, 5), round(lon, 5), name.lower())
                        if pk not in seen_pins:
                            seen_pins.add(pk)
                            cat_pins.append([round(lat, 5), round(lon, 5), name, code])
                        matched_county = key
                        break
                if matched_county:
                    break

        new_pins[cat_key] = cat_pins

        for key in COUNTY_CODES:
            feats = county_meta[key][0]
            data_map, names_out, unnamed_out, scores, total = {}, {}, {}, [], 0
            for f in feats:
                gid = str(f["properties"]["GEOID"])
                pop = float(f["properties"].get("population") or 0)
                c = per_c[key][gid]
                sc = round((c / pop) * 1000.0, 3) if pop > 0 else 0.0
                data_map[gid] = [c, sc]
                scores.append(sc)
                total += c
                if per_n[key][gid]: names_out[gid] = sorted(per_n[key][gid], key=lambda x: x.lower())
                if per_u[key][gid]: unnamed_out[gid] = per_u[key][gid]
            br = compute_breaks(scores)
            counties[key]["categories"][cat_key] = {
                "label": cfg["label"],
                "breaks": br,
                "max": round(max(scores), 1) if scores else 0.0,
                "total": total,
                "counts": bucket_counts(scores, br),
                "data": data_map,
                "names": names_out,
                "unnamed": unnamed_out,
            }
        print(f"  Matched {len(cat_pins)} pins across Tampa Bay")
        time.sleep(2.0)


    for key, prefix in COUNTY_FIPS.items():
        print(f"Refreshing median_income for {key}...")
        try:
            inc = fetch_county_income(prefix)
            feats = counties[key]["geojson"]["features"]
            updated = 0
            for f in feats:
                gid = str(f["properties"]["GEOID"])
                if gid in inc:
                    f["properties"]["median_income"] = inc[gid]
                    updated += 1
            print(f"  Refreshed median_income: {updated}/{len(feats)} tracts")
        except Exception as err:
            print(f"  WARNING: keeping existing median_income for {key} ({err})")

    grand_total = 0
    for key in COUNTY_CODES:
        all_entry = rebuild_all_category(counties[key])
        ordered = {"all": all_entry}
        for k in CATEGORIES:
            if k in counties[key]["categories"]:
                ordered[k] = counties[key]["categories"][k]
        counties[key]["categories"] = ordered
        grand_total += all_entry["total"]
        Path(f"{key}.json").write_text(json.dumps(counties[key], separators=(",", ":")), encoding="utf-8")
        print(f"Saved {key}.json (All: {all_entry['total']:,})")

    pins_path.write_text(json.dumps(new_pins, separators=(",", ":")), encoding="utf-8")
    now = datetime.datetime.now(datetime.timezone.utc)
    meta = {
        "updated": now.strftime("%Y-%m-%d"),
        "updated_label": now.strftime("%b %-d, %Y"),
        "total_pois": grand_total,
    }
    Path("meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"Saved pins.json ({sum(len(v) for v in new_pins.values()):,} pins) and meta.json ({meta['updated_label']})")


if __name__ == "__main__":
    main()
