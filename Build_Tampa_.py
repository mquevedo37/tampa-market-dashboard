#!/usr/bin/env python3
"""
Build the multi-county Tampa Bay Market Saturation Dashboard
(Hillsborough + Pinellas + Pasco) with lazy-loaded per-county JSON files.

Zero external dependencies (Python 3 standard library only).

Usage:
    python3 build_tampa_bay.py
    python3 build_tampa_bay.py --out tampa_bay_build
    python3 build_tampa_bay.py --refresh
"""

import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# Counties & Business Categories (edit these freely!)
# ---------------------------------------------------------------------------
COUNTIES = {
    "hillsborough": {"label": "Hillsborough County", "fips": "057"},
    "pinellas": {"label": "Pinellas County", "fips": "103"},
    "pasco": {"label": "Pasco County", "fips": "101"},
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

TIGERWEB_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/"
    "TIGERweb/tigerWMS_Census2020/MapServer/6/query"
)
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
USER_AGENT = "tampa-market-dashboard/2.0 (https://github.com/mquevedo37/tampa-market-dashboard)"


def http_get_json(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def round_coords(coords, ndigits=5):
    if isinstance(coords, (int, float)):
        return round(coords, ndigits)
    return [round_coords(c, ndigits) for c in coords]


def geom_bbox(geom):
    pts = []
    def collect(c):
        if isinstance(c, list) and c and isinstance(c[0], (int, float)):
            pts.append(c)
        elif isinstance(c, list):
            for x in c:
                collect(x)
    collect(geom.get("coordinates", []))
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    return [min(lons), min(lats), max(lons), max(lats)]


def fetch_county_tracts(fips):
    params = urllib.parse.urlencode({
        "where": f"STATE='12' AND COUNTY='{fips}'",
        "outFields": "GEOID,NAME,POP100",
        "returnGeometry": "true",
        "f": "geojson",
    })
    fc = http_get_json(f"{TIGERWEB_URL}?{params}", timeout=90)
    features = fc.get("features", [])
    if not features:
        raise RuntimeError(f"TIGERweb returned 0 features for county FIPS {fips}")

    # Optional ACS 5-Year 2023 population override (uses CENSUS_API_KEY if set)
    pop_source = "US Census 2020 (POP100)"
    acs_pop = {}
    api_key = os.environ.get("CENSUS_API_KEY", "").strip()
    try:
        acs_params = {
            "get": "B01003_001E",
            "for": "tract:*",
            "in": f"state:12 county:{fips}",
        }
        if api_key:
            acs_params["key"] = api_key
        acs_url = "https://api.census.gov/data/2023/acs/acs5?" + urllib.parse.urlencode(acs_params)
        req = urllib.request.Request(acs_url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            text = resp.read().decode("utf-8")
        if text.lstrip().startswith("["):
            rows = json.loads(text)
            for row in rows[1:]:
                val, st, co, tr = row
                if val is not None and val != "":
                    acs_pop[f"{st}{co}{tr}"] = int(float(val))
            if acs_pop:
                pop_source = "US Census ACS 5-Year (2023)"
    except Exception:
        pass

    clean_features = []
    all_lons, all_lats = [], []
    for f in features:
        props = f.get("properties") or {}
        geoid = str(props.get("GEOID", ""))
        name = props.get("NAME") or f"Tract {geoid}"
        pop = acs_pop.get(geoid, int(props.get("POP100") or 0))
        geom = {
            "type": f["geometry"]["type"],
            "coordinates": round_coords(f["geometry"]["coordinates"], 5),
        }
        bb = geom_bbox(geom)
        all_lons.extend([bb[0], bb[2]])
        all_lats.extend([bb[1], bb[3]])
        clean_features.append({
            "type": "Feature",
            "properties": {
                "GEOID": geoid,
                "NAMELSAD": name,
                "population": pop,
            },
            "geometry": geom,
            "_bbox": bb,
        })

    county_bbox = [round(min(all_lons), 5), round(min(all_lats), 5), round(max(all_lons), 5), round(max(all_lats), 5)]
    return clean_features, county_bbox, pop_source


def point_in_ring(lon, lat, ring):
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def point_in_geometry(lon, lat, geom):
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    if gtype == "Polygon":
        if not coords or not point_in_ring(lon, lat, coords[0]):
            return False
        return not any(point_in_ring(lon, lat, h) for h in coords[1:])
    if gtype == "MultiPolygon":
        for poly in coords:
            if poly and point_in_ring(lon, lat, poly[0]):
                if not any(point_in_ring(lon, lat, h) for h in poly[1:]):
                    return True
    return False


def build_overpass_query(tags, bbox):
    west, south, east, north = bbox
    bb = f"({south},{west},{north},{east})"
    clauses = []
    for k, v in tags:
        clauses.append(f'  node["{k}"="{v}"]{bb};')
        clauses.append(f'  way["{k}"="{v}"]{bb};')
    return "[out:json][timeout:45];\n(\n" + "\n".join(clauses) + "\n);\nout center tags;"


def fetch_overpass(tags, bbox):
    data = urllib.parse.urlencode({"data": build_overpass_query(tags, bbox)}).encode("utf-8")
    last_err = None
    for endpoint in OVERPASS_ENDPOINTS:
        req = urllib.request.Request(endpoint, data=data, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            seen = set()
            pois = []
            for el in payload.get("elements", []):
                eid = (el.get("type"), el.get("id"))
                if eid in seen:
                    continue
                seen.add(eid)
                if "lat" in el and "lon" in el:
                    lon, lat = float(el["lon"]), float(el["lat"])
                elif "center" in el:
                    c = el["center"]
                    lon, lat = float(c["lon"]), float(c["lat"])
                else:
                    continue
                el_tags = el.get("tags") or {}
                name = (el_tags.get("name") or el_tags.get("brand") or "").strip()
                pois.append((eid, lon, lat, name))
            return pois
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as e:
            last_err = e
            print(f"      Overpass {endpoint} failed ({e}); trying fallback...")
    raise RuntimeError(f"All Overpass endpoints failed: {last_err}")


def nice_break(val):
    if val <= 0.15:
        return round(max(0.05, val), 2)
    if val <= 0.6:
        return round(round(val * 20) / 20, 2)
    if val <= 2.5:
        return round(round(val * 4) / 4, 2)
    if val <= 10:
        return round(round(val * 2) / 2, 1)
    return float(round(val))


def compute_breaks(scores):
    nz = sorted(v for v in scores if v > 0)
    if len(nz) < 6:
        return [0.25, 0.5, 1.0, 2.0]

    def pct(p):
        idx = (p / 100.0) * (len(nz) - 1)
        lo = int(math.floor(idx))
        hi = int(math.ceil(idx))
        return nz[lo] * (1 - (idx - lo)) + nz[hi] * (idx - lo)

    breaks = []
    for r in [pct(25), pct(50), pct(75), pct(92)]:
        b = nice_break(r)
        if breaks and b <= breaks[-1]:
            step = 0.1 if breaks[-1] < 1.0 else (0.5 if breaks[-1] < 5.0 else 1.0)
            b = round(breaks[-1] + step, 2)
        breaks.append(b)
    return breaks


def bucket_counts(scores, breaks):
    b1, b2, b3, b4 = breaks
    counts = [0, 0, 0, 0, 0, 0]
    for v in scores:
        if v == 0:
            counts[0] += 1
        elif v < b1:
            counts[1] += 1
        elif v < b2:
            counts[2] += 1
        elif v < b3:
            counts[3] += 1
        elif v < b4:
            counts[4] += 1
        else:
            counts[5] += 1
    return counts


def assign_pois_to_tracts(pois, tracts, label, include_names=True):
    counts_by = {t["properties"]["GEOID"]: 0 for t in tracts}
    names_by = {t["properties"]["GEOID"]: set() for t in tracts}
    unnamed_by = {t["properties"]["GEOID"]: 0 for t in tracts}
    matched = 0

    for _eid, lon, lat, name in pois:
        for t in tracts:
            minx, miny, maxx, maxy = t["_bbox"]
            if minx <= lon <= maxx and miny <= lat <= maxy:
                if point_in_geometry(lon, lat, t["geometry"]):
                    gid = t["properties"]["GEOID"]
                    counts_by[gid] += 1
                    matched += 1
                    if include_names:
                        if name:
                            names_by[gid].add(name)
                        else:
                            unnamed_by[gid] += 1
                    break

    data_map, names_out, unnamed_out, scores = {}, {}, {}, []
    for t in tracts:
        gid = t["properties"]["GEOID"]
        pop = float(t["properties"]["population"] or 0)
        c = counts_by[gid]
        s = round((c / pop) * 1000.0, 3) if pop > 0 else 0.0
        data_map[gid] = [c, s]
        scores.append(s)
        if include_names and names_by[gid]:
            names_out[gid] = sorted(names_by[gid], key=lambda x: x.lower())
        if include_names and unnamed_by[gid] > 0:
            unnamed_out[gid] = unnamed_by[gid]

    breaks = compute_breaks(scores)
    return {
        "label": label,
        "breaks": breaks,
        "max": round(max(scores), 1) if scores else 0.0,
        "total": matched,
        "counts": bucket_counts(scores, breaks),
        "data": data_map,
        "names": names_out,
        "unnamed": unnamed_out,
    }


def write_index_html(out_dir):
    html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
  <title>Tampa Bay Market Saturation Dashboard</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css" />
  <script src="https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js"></script>
  <style>
    html, body, #map { width: 100%; height: 100%; margin: 0; padding: 0; background: #0f172a; }
    .dark-tiles { filter: invert(100%) hue-rotate(180deg) brightness(95%) contrast(90%); }
    .foliumtooltip { font-size: 12px; font-weight: 600; color: #1e293b; }
    .foliumtooltip table { margin: auto; border-collapse: collapse; }
    .foliumtooltip th { text-align: left; padding: 2px 8px 2px 2px; color: #475569; }
    .foliumtooltip td { padding: 2px; font-variant-numeric: tabular-nums; }

    .ctrl-bar {
      position: fixed; top: 12px; left: 56px; z-index: 1001;
      display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
      padding: 8px 12px; border-radius: 10px;
      background: rgba(18, 22, 28, 0.90);
      backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px);
      border: 1px solid rgba(255, 255, 255, 0.16);
      box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
      color: #f1f5f9;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 12px; max-width: calc(100vw - 80px);
    }
    .ctrl-group { display: flex; align-items: center; gap: 6px; }
    .ctrl-bar label { font-weight: 700; color: #fff; white-space: nowrap; }
    .ctrl-bar select {
      background: rgba(30, 36, 46, 0.95); color: #f8fafc;
      border: 1px solid rgba(255, 255, 255, 0.22); border-radius: 6px;
      padding: 5px 8px; font-size: 12px; cursor: pointer; outline: none;
    }
    .ctrl-bar select:hover, .ctrl-bar select:focus { border-color: #feb24c; }

    .underserved-wrap {
      position: fixed; top: 64px; left: 56px; z-index: 1001;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 12px; color: #f1f5f9; max-width: calc(100vw - 72px);
    }
    .underserved-toggle {
      display: inline-flex; align-items: center; gap: 7px;
      padding: 7px 12px; border-radius: 10px;
      background: rgba(18, 22, 28, 0.90);
      backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px);
      border: 1px solid rgba(255, 255, 255, 0.16);
      box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
      color: #f8fafc; font-size: 12px; font-weight: 700; cursor: pointer;
    }
    .underserved-toggle:hover { border-color: #feb24c; }
    .underserved-panel {
      margin-top: 6px; width: 288px; max-width: calc(100vw - 72px);
      border-radius: 10px; background: rgba(18, 22, 28, 0.92);
      backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px);
      border: 1px solid rgba(255, 255, 255, 0.16);
      box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45);
      padding: 10px 12px; display: none;
    }
    .underserved-panel.open { display: block; }
    .up-title { font-size: 12.5px; font-weight: 700; color: #fff; }
    .up-sub { font-size: 10.5px; color: #94a3b8; margin: 1px 0 7px; }
    .up-pills { display: flex; align-items: center; gap: 5px; margin-bottom: 8px; }
    .up-pills-lbl { font-size: 10.5px; color: #94a3b8; margin-right: 2px; }
    .up-pill {
      background: rgba(255, 255, 255, 0.06); color: #cbd5e1;
      border: 1px solid rgba(255, 255, 255, 0.14); border-radius: 999px;
      padding: 2px 8px; font-size: 10.5px; cursor: pointer;
    }
    .up-pill.active { background: #feb24c; color: #111827; border-color: #feb24c; font-weight: 700; }
    .up-list { max-height: 260px; overflow-y: auto; display: flex; flex-direction: column; gap: 4px; }
    .up-row {
      display: flex; align-items: center; gap: 8px; width: 100%; text-align: left;
      background: rgba(255, 255, 255, 0.04); border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 7px; padding: 6px 8px; color: #e2e8f0; cursor: pointer;
    }
    .up-row:hover { background: rgba(254, 178, 76, 0.14); border-color: rgba(254, 178, 76, 0.45); }
    .up-rank { font-size: 10.5px; font-weight: 700; color: #fef08a; min-width: 22px; }
    .up-info { flex: 1; min-width: 0; }
    .up-name { font-size: 11.5px; font-weight: 600; color: #f8fafc; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .up-meta { font-size: 10px; color: #94a3b8; }
    .up-score { font-size: 11px; font-weight: 700; padding: 2px 6px; border-radius: 5px; background: rgba(255,255,178,0.14); color: #fef08a; white-space: nowrap; }

    .saturation-legend {
      position: fixed; bottom: 24px; left: 16px; z-index: 1000;
      width: 268px; max-width: calc(100vw - 32px); padding: 12px 14px; border-radius: 10px;
      background: rgba(18, 22, 28, 0.90);
      backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px);
      border: 1px solid rgba(255, 255, 255, 0.16);
      box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
      color: #f1f5f9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 12px; line-height: 1.4;
    }
    .sl-title { font-size: 13px; font-weight: 700; color: #fff; margin: 0 0 2px; }
    .sl-subtitle { font-size: 11px; color: #cbd5e1; margin: 0 0 9px; }
    .sl-bar {
      height: 10px; border-radius: 5px; border: 1px solid rgba(255,255,255,0.2);
      background: linear-gradient(to right,
        #ffffb2 0%, #ffffb2 16.6%, #fed976 16.6%, #fed976 33.3%,
        #feb24c 33.3%, #feb24c 50%, #fd8d3c 50%, #fd8d3c 66.6%,
        #f03b20 66.6%, #f03b20 83.3%, #bd0026 83.3%, #bd0026 100%);
    }
    .sl-ends { display: flex; justify-content: space-between; font-size: 10px; color: #cbd5e1; margin: 3px 0 9px; }
    .sl-rows { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
    .sl-row { display: flex; align-items: center; gap: 7px; font-size: 11px; }
    .sl-swatch { width: 13px; height: 13px; border-radius: 3px; flex-shrink: 0; border: 1px solid rgba(0,0,0,0.35); opacity: 0.85; }
    .sl-range { font-variant-numeric: tabular-nums; font-weight: 600; color: #f8fafc; min-width: 64px; }
    .sl-label { color: #cbd5e1; }
    .sl-count { margin-left: auto; color: #94a3b8; font-variant-numeric: tabular-nums; font-size: 10.5px; }
    .sl-note { font-size: 10.5px; color: #94a3b8; border-top: 1px solid rgba(255,255,255,0.12); padding-top: 6px; margin: 0; }

    .tract-detail-card {
      position: fixed; bottom: 32px; right: 16px; z-index: 1002;
      width: 300px; max-width: calc(100vw - 32px); padding: 13px 15px; border-radius: 10px;
      background: rgba(18, 22, 28, 0.92);
      backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px);
      border: 1px solid rgba(255, 255, 255, 0.18);
      box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45);
      color: #f1f5f9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 12px; line-height: 1.4; display: none;
    }
    .tract-detail-card.open { display: block; }
    .tdc-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 8px; }
    .tdc-title { font-size: 13px; font-weight: 700; color: #fff; }
    .tdc-sub { font-size: 11px; color: #94a3b8; margin-top: 1px; }
    .tdc-close { background: transparent; border: none; color: #94a3b8; font-size: 18px; line-height: 1; cursor: pointer; }
    .tdc-close:hover { color: #fff; }
    .tdc-stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; margin-bottom: 10px; }
    .tdc-stat { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.08); border-radius: 6px; padding: 5px 6px; text-align: center; }
    .tdc-stat-val { font-size: 12.5px; font-weight: 700; color: #f8fafc; font-variant-numeric: tabular-nums; }
    .tdc-stat-lbl { font-size: 9.5px; color: #94a3b8; text-transform: uppercase; }
    .tdc-list-title { font-size: 11px; font-weight: 600; color: #cbd5e1; margin: 0 0 5px; padding-top: 7px; border-top: 1px solid rgba(255,255,255,0.12); }
    .tdc-list { max-height: 220px; overflow-y: auto; margin: 0; padding: 0 0 0 16px; color: #e2e8f0; font-size: 11.5px; }
    .tdc-list li { margin: 2px 0; }
    .tdc-empty { margin: 0; padding: 8px 10px; border-radius: 6px; background: rgba(255,255,178,0.08); border: 1px solid rgba(255,255,178,0.2); color: #fef08a; font-size: 11.5px; }
    .tdc-note { margin: 6px 0 0; font-size: 10.5px; color: #94a3b8; }

    .status-banner {
      position: fixed; top: 12px; left: 50%; transform: translateX(-50%); z-index: 1005;
      padding: 8px 14px; border-radius: 8px; display: none;
      background: rgba(127, 29, 29, 0.94); border: 1px solid rgba(248, 113, 113, 0.5);
      color: #fee2e2; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 12px; max-width: calc(100vw - 32px);
    }
    .status-banner.show { display: block; }
  </style>
</head>
<body>
  <div id="map"></div>
  <div id="status-banner" class="status-banner"></div>

  <div class="ctrl-bar" role="region" aria-label="Map Filters">
    <div class="ctrl-group">
      <label for="county-select">County:</label>
      <select id="county-select">
        <option value="hillsborough">Hillsborough County</option>
        <option value="pinellas">Pinellas County</option>
        <option value="pasco">Pasco County</option>
      </select>
    </div>
    <div class="ctrl-group">
      <label for="category-select">Business Category:</label>
      <select id="category-select">
        <option value="all">All</option>
      </select>
    </div>
  </div>

  <div class="underserved-wrap" role="region" aria-label="Top Underserved Areas">
    <button type="button" id="up-toggle" class="underserved-toggle" aria-expanded="false" aria-controls="up-panel">
      <span id="up-caret">&#9656;</span>
      <span>Top Opportunities</span>
    </button>
    <div id="up-panel" class="underserved-panel">
      <div class="up-title">Top 10 Underserved Tracts</div>
      <div class="up-sub" id="up-sub">Lowest saturation &middot; highest population</div>
      <div class="up-pills">
        <span class="up-pills-lbl">Min pop:</span>
        <button type="button" class="up-pill active" data-pop="1000">1,000+</button>
        <button type="button" class="up-pill" data-pop="2500">2,500+</button>
        <button type="button" class="up-pill" data-pop="5000">5,000+</button>
      </div>
      <div id="up-list" class="up-list"></div>
    </div>
  </div>

  <div class="saturation-legend" role="region" aria-label="Market Saturation Legend">
    <div class="sl-title">Market Saturation</div>
    <div class="sl-subtitle" id="sl-subtitle">All per 1,000 residents</div>
    <div class="sl-bar" aria-hidden="true"></div>
    <div class="sl-ends" id="sl-ends"><span>0 · None</span><span>Moderate</span><span>Saturated</span></div>
    <div class="sl-rows" id="sl-rows"></div>
    <p class="sl-note" id="sl-note">Loading county data…</p>
  </div>

  <div id="tract-detail-card" class="tract-detail-card" role="dialog" aria-label="Tract Business Details">
    <div class="tdc-header">
      <div>
        <div class="tdc-title" id="tdc-title">Tract Details</div>
        <div class="tdc-sub" id="tdc-sub"></div>
      </div>
      <button type="button" class="tdc-close" id="tdc-close" aria-label="Close details">&times;</button>
    </div>
    <div id="tdc-body"></div>
  </div>

  <script>
    (function() {
      var map = L.map("map", { center: [27.9506, -82.4572], zoom: 11, zoomControl: true });

      var lightTiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; <a href='https://www.openstreetmap.org/copyright'>OpenStreetMap</a> contributors"
      });
      var darkTiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        className: "dark-tiles",
        attribution: "&copy; <a href='https://www.openstreetmap.org/copyright'>OpenStreetMap</a> contributors"
      }).addTo(map);

      var tractLayer = null;
      var countyCache = {};
      var activeCounty = "hillsborough";
      var activeCategory = "all";
      var minPop = 1000;
      var selectedFeature = null;
      var highlightedLayer = null;
      var highlightTimer = null;

      var layerControl = L.control.layers(
        { "☀️ Light Mode": lightTiles, "🌙 Dark Mode": darkTiles },
        {},
        { position: "topright", collapsed: false }
      ).addTo(map);

      function fmt(n) { return Number.isInteger(n) ? String(n) : String(Number(n.toFixed(2))); }
      function escapeHtml(s) {
        return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
      }
      function showError(msg) {
        var b = document.getElementById("status-banner");
        b.textContent = msg;
        b.classList.add("show");
      }
      function clearError() { document.getElementById("status-banner").classList.remove("show"); }

      function styleForFeature(feature) {
        var cData = countyCache[activeCounty];
        var cat = cData && cData.categories[activeCategory];
        var v = 0, br = [0.5, 1.5, 3.0, 6.0];
        if (cat && feature && feature.properties) {
          var rec = cat.data[String(feature.properties.GEOID)];
          v = rec ? rec[1] : 0;
          br = cat.breaks;
        }
        var fill = "#bd0026";
        if (v === 0) fill = "#ffffb2";
        else if (v < br[0]) fill = "#fed976";
        else if (v < br[1]) fill = "#feb24c";
        else if (v < br[2]) fill = "#fd8d3c";
        else if (v < br[3]) fill = "#f03b20";
        return { color: "black", fillColor: fill, fillOpacity: 0.6, opacity: 0.25, weight: 1 };
      }

      function populateCategories(cData) {
        var sel = document.getElementById("category-select");
        var keys = Object.keys(cData.categories);
        if (!cData.categories[activeCategory]) activeCategory = keys[0];
        sel.innerHTML = keys.map(function(k) {
          var cat = cData.categories[k];
          return '<option value="' + k + '"' + (k === activeCategory ? ' selected' : '') + '>' +
            escapeHtml(cat.label) + ' (' + cat.total.toLocaleString() + ')</option>';
        }).join("");
      }

      function updateLegend() {
        var cData = countyCache[activeCounty];
        if (!cData) return;
        var cat = cData.categories[activeCategory];
        if (!cat) return;
        var b = cat.breaks, c = cat.counts;
        document.getElementById("sl-subtitle").textContent =
          cat.label + " per 1,000 residents (capped at " + fmt(b[3]) + "+)";
        document.getElementById("sl-ends").innerHTML =
          "<span>0 · None</span><span>" + fmt(b[1]) + " · Moderate</span><span>" + fmt(b[3]) + "+ · Saturated</span>";
        var items = [
          ["#ffffb2", "0", "None (Opportunity)", c[0]],
          ["#fed976", "0.01 – " + fmt(b[0]), "Very Low", c[1]],
          ["#feb24c", fmt(b[0]) + " – " + fmt(b[1]), "Low–Moderate", c[2]],
          ["#fd8d3c", fmt(b[1]) + " – " + fmt(b[2]), "Moderate", c[3]],
          ["#f03b20", fmt(b[2]) + " – " + fmt(b[3]), "High", c[4]],
          ["#bd0026", fmt(b[3]) + "+", "Very Saturated", c[5]]
        ];
        document.getElementById("sl-rows").innerHTML = items.map(function(it) {
          return '<div class="sl-row"><span class="sl-swatch" style="background:' + it[0] + '"></span>' +
            '<span class="sl-range">' + it[1] + '</span><span class="sl-label">' + it[2] + '</span>' +
            '<span class="sl-count">' + it[3] + '</span></div>';
        }).join("");
        document.getElementById("sl-note").textContent =
          cData.county + " · " + cat.total.toLocaleString() + " POIs (max " + cat.max +
          " per 1k) · " + cData.pop_source + ". Click any tract for names.";
      }

      function renderTractCard(feature) {
        var card = document.getElementById("tract-detail-card");
        var cData = countyCache[activeCounty];
        if (!cData || !feature || !feature.properties) return;
        var cat = cData.categories[activeCategory];
        var p = feature.properties;
        var gid = String(p.GEOID);
        var pop = Number(p.population || 0);
        var rec = (cat && cat.data && cat.data[gid]) ? cat.data[gid] : [0, 0];
        document.getElementById("tdc-title").textContent = p.NAMELSAD || ("Tract " + gid);
        document.getElementById("tdc-sub").textContent = cData.county + " · " + gid + " · " + cat.label;

        var body = '<div class="tdc-stats">' +
          '<div class="tdc-stat"><div class="tdc-stat-val">' + pop.toLocaleString() + '</div><div class="tdc-stat-lbl">Population</div></div>' +
          '<div class="tdc-stat"><div class="tdc-stat-val">' + rec[0].toLocaleString() + '</div><div class="tdc-stat-lbl">Count</div></div>' +
          '<div class="tdc-stat"><div class="tdc-stat-val">' + rec[1].toLocaleString() + '</div><div class="tdc-stat-lbl">Per 1k</div></div>' +
        '</div>';

        if (rec[0] === 0) {
          body += '<p class="tdc-empty">No ' + escapeHtml(cat.label) + ' mapped here &mdash; potential opportunity!</p>';
        } else {
          var names = (cat.names && cat.names[gid]) ? cat.names[gid] : [];
          var unnamed = (cat.unnamed && cat.unnamed[gid]) ? cat.unnamed[gid] : 0;
          body += '<div class="tdc-list-title">' + escapeHtml(cat.label) + ' in this tract (' + rec[0].toLocaleString() + ')</div>';
          if (names.length) {
            body += '<ul class="tdc-list">' + names.map(function(n) { return '<li>' + escapeHtml(n) + '</li>'; }).join("") + '</ul>';
          }
          if (unnamed > 0) {
            body += '<p class="tdc-note">+ ' + unnamed + ' unnamed location' + (unnamed === 1 ? '' : 's') + ' in OpenStreetMap.</p>';
          }
        }
        document.getElementById("tdc-body").innerHTML = body;
        card.classList.add("open");
      }

      function clearHighlight() {
        if (highlightTimer) { clearTimeout(highlightTimer); highlightTimer = null; }
        if (highlightedLayer && tractLayer) tractLayer.resetStyle(highlightedLayer);
        highlightedLayer = null;
      }

      function renderTopList() {
        var cData = countyCache[activeCounty];
        if (!cData || !tractLayer) return;
        var cat = cData.categories[activeCategory];
        document.getElementById("up-sub").textContent = cData.county + " · " + cat.label + " · min " + minPop.toLocaleString() + "+";
        var rows = [];
        tractLayer.eachLayer(function(l) {
          var p = l.feature.properties;
          var pop = Number(p.population || 0);
          if (pop < minPop) return;
          var gid = String(p.GEOID);
          var rec = cat.data[gid] || [0, 0];
          rows.push({ gid: gid, name: p.NAMELSAD || ("Tract " + gid), pop: pop, count: rec[0], score: rec[1], feature: l.feature, layer: l });
        });
        rows.sort(function(a, b) { return a.score !== b.score ? a.score - b.score : b.pop - a.pop; });
        var top = rows.slice(0, 10);
        var listEl = document.getElementById("up-list");
        if (!top.length) {
          listEl.innerHTML = '<p class="tdc-note">No tracts meet the minimum population filter.</p>';
          return;
        }
        listEl.innerHTML = top.map(function(it, i) {
          return '<button type="button" class="up-row" data-idx="' + i + '">' +
            '<span class="up-rank">#' + (i + 1) + '</span>' +
            '<span class="up-info"><span class="up-name">' + escapeHtml(it.name) + '</span><br>' +
            '<span class="up-meta">Pop ' + it.pop.toLocaleString() + ' &middot; ' + it.count + ' found</span></span>' +
            '<span class="up-score">' + (it.score === 0 ? "0/1k" : it.score.toFixed(2) + "/1k") + '</span></button>';
        }).join("");
        Array.prototype.forEach.call(listEl.querySelectorAll(".up-row"), function(btn) {
          btn.addEventListener("click", function() {
            var it = top[Number(btn.getAttribute("data-idx"))];
            if (!it) return;
            clearHighlight();
            map.fitBounds(it.layer.getBounds(), { padding: [60, 60], maxZoom: 13 });
            it.layer.setStyle({ color: "#38bdf8", weight: 3.5, opacity: 1 });
            it.layer.bringToFront();
            highlightedLayer = it.layer;
            highlightTimer = setTimeout(clearHighlight, 3500);
            selectedFeature = it.feature;
            renderTractCard(it.feature);
          });
        });
      }

      function renderCountyLayer(cData) {
        if (tractLayer) {
          layerControl.removeLayer(tractLayer);
          map.removeLayer(tractLayer);
        }
        tractLayer = L.geoJSON(cData.geojson, {
          style: styleForFeature,
          onEachFeature: function(feature, layer) {
            layer.bindTooltip(function() {
              var cat = cData.categories[activeCategory];
              var gid = String(feature.properties.GEOID);
              var rec = (cat && cat.data[gid]) ? cat.data[gid] : [0, 0];
              return '<table>' +
                '<tr><th>Tract ID:</th><td>' + gid + '</td></tr>' +
                '<tr><th>Population:</th><td>' + Number(feature.properties.population || 0).toLocaleString() + '</td></tr>' +
                '<tr><th>' + escapeHtml(cat.label) + ':</th><td>' + rec[0].toLocaleString() + '</td></tr>' +
                '<tr><th>Score (Per 1k):</th><td>' + rec[1].toLocaleString() + '</td></tr></table>';
            }, { className: "foliumtooltip", sticky: false });
            layer.on("click", function() {
              selectedFeature = feature;
              renderTractCard(feature);
            });
          }
        }).addTo(map);
        layerControl.addOverlay(tractLayer, "📊 Market Saturation Layer");
        map.fitBounds(tractLayer.getBounds(), { padding: [20, 20] });
      }

      function loadCounty(key) {
        activeCounty = key;
        clearError();
        if (countyCache[key]) {
          populateCategories(countyCache[key]);
          renderCountyLayer(countyCache[key]);
          updateLegend();
          renderTopList();
          selectedFeature = null;
          document.getElementById("tract-detail-card").classList.remove("open");
          return;
        }
        document.getElementById("sl-note").textContent = "Loading " + key + " data…";
        fetch("data/" + key + ".json")
          .then(function(r) {
            if (!r.ok) throw new Error("HTTP " + r.status);
            return r.json();
          })
          .then(function(data) {
            countyCache[key] = data;
            populateCategories(data);
            renderCountyLayer(data);
            updateLegend();
            renderTopList();
            selectedFeature = null;
            document.getElementById("tract-detail-card").classList.remove("open");
          })
          .catch(function() {
            var msg = window.location.protocol === "file:"
              ? "Local file:// blocked fetch('data/" + key + ".json'). Run: python3 -m http.server 8000 — then open http://localhost:8000 (GitHub Pages works natively)."
              : "Could not load data/" + key + ".json.";
            showError(msg);
          });
      }

      document.getElementById("county-select").addEventListener("change", function(e) { loadCounty(e.target.value); });
      document.getElementById("category-select").addEventListener("change", function(e) {
        activeCategory = e.target.value;
        if (tractLayer) tractLayer.setStyle(styleForFeature);
        updateLegend();
        renderTopList();
        if (selectedFeature) renderTractCard(selectedFeature);
      });
      document.getElementById("tdc-close").addEventListener("click", function() {
        selectedFeature = null;
        document.getElementById("tract-detail-card").classList.remove("open");
      });

      var upToggle = document.getElementById("up-toggle");
      var upPanel = document.getElementById("up-panel");
      var upCaret = document.getElementById("up-caret");
      function setUpOpen(open) {
        upPanel.classList.toggle("open", open);
        upToggle.setAttribute("aria-expanded", open ? "true" : "false");
        upCaret.innerHTML = open ? "&#9662;" : "&#9656;";
      }
      upToggle.addEventListener("click", function() { setUpOpen(!upPanel.classList.contains("open")); });
      setUpOpen(window.innerWidth >= 1024 && window.innerHeight >= 760);

      Array.prototype.forEach.call(document.querySelectorAll(".up-pill"), function(pill) {
        pill.addEventListener("click", function() {
          minPop = Number(pill.getAttribute("data-pop")) || 1000;
          Array.prototype.forEach.call(document.querySelectorAll(".up-pill"), function(p) {
            p.classList.toggle("active", p === pill);
          });
          renderTopList();
        });
      });

      loadCounty("hillsborough");
    })();
  </script>
</body>
</html>
"""
    (out_dir / "index.html").write_text(html, encoding="utf-8")


def main():
    out_dir = Path("tampa_bay_dashboard")
    refresh = "--refresh" in sys.argv
    if "--out" in sys.argv:
        idx = sys.argv.index("--out")
        if idx + 1 < len(sys.argv):
            out_dir = Path(sys.argv[idx + 1])

    data_dir = out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    write_index_html(out_dir)

    for key, cfg in COUNTIES.items():
        out_file = data_dir / f"{key}.json"
        if out_file.exists() and not refresh:
            print(f"[SKIP] {out_file} already exists (use --refresh to rebuild)")
            continue

        print(f"\n=== Building {cfg['label']} (FIPS {cfg['fips']}) ===")
        tracts, bbox, pop_source = fetch_county_tracts(cfg["fips"])
        print(f"  Fetched {len(tracts)} tracts ({pop_source}), bbox={bbox}")

        categories_out = {}
        all_pois_seen = {}

        for cat_key, cat_cfg in CATEGORIES.items():
            print(f"    Fetching {cat_cfg['label']} from Overpass...")
            try:
                pois = fetch_overpass(cat_cfg["tags"], bbox)
            except RuntimeError as e:
                print(f"    WARNING: skipping {cat_cfg['label']}: {e}")
                continue
            for eid, lon, lat, name in pois:
                all_pois_seen[eid] = (eid, lon, lat, name)
            cat_entry = assign_pois_to_tracts(pois, tracts, cat_cfg["label"], include_names=True)
            categories_out[cat_key] = cat_entry
            print(f"      Matched {cat_entry['total']} POIs (breaks: {cat_entry['breaks']})")
            time.sleep(1.5)

        all_entry = assign_pois_to_tracts(list(all_pois_seen.values()), tracts, "All", include_names=True)
        ordered = {"all": all_entry}
        ordered.update(categories_out)

        # Strip internal _bbox before saving
        clean_geo = [
            {"type": "Feature", "properties": t["properties"], "geometry": t["geometry"]}
            for t in tracts
        ]
        payload = {
            "county": cfg["label"],
            "fips": cfg["fips"],
            "pop_source": pop_source,
            "bbox": bbox,
            "geojson": {"type": "FeatureCollection", "features": clean_geo},
            "categories": ordered,
        }
        out_file.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        print(f"  Saved {out_file} ({out_file.stat().st_size / 1024:.0f} KB, All POIs: {all_entry['total']})")

    print(f"\nDone! Output ready in: {out_dir}/")
    print(f"Local preview: cd {out_dir} && python3 -m http.server 8000")
    print("Then open:     http://localhost:8000")


if __name__ == "__main__":
    main()