# Tampa Bay Market Saturation Dashboard

An interactive site-selection and retail gap map covering **Hillsborough**, **Pinellas**, and **Pasco** counties in Tampa Bay, Florida — helping entrepreneurs, franchisees, and brokers spot underserved neighborhoods before signing a lease.

**[Live Demo → mquevedo37.github.io/tampa-market-dashboard](https://mquevedo37.github.io/tampa-market-dashboard/)**

---

## Key Features

- **Multi-county coverage (`741` Census tracts · `5,653` POIs):** Switch between **All Tampa Bay** (combined default view), **Hillsborough County**, **Pinellas County**, and **Pasco County** with lazy-loaded county JSON files.
- **8 Business Categories:** Explore **All**, **Coffee & Cafes**, **Restaurants**, **Fast Food & Fast Casual**, **Gyms & Fitness**, **Grocery & Markets**, **Barbers & Salons**, and **Ice Cream Shops** — with automatic capped 6-band `YlOrRd` scaling so outliers never wash out the map.
- **Median Household Income (`728 / 741` tracts, `98.2%`):** Displayed on tract hover tooltips, inside the 2×2 **Tract Detail Card**, and as a filter inside **Top Opportunities**.
- **Top Opportunities Panel:** Collapsible ranked list of the top 10 highest-population underserved tracts with **Min pop** (`1,000+`, `2,500+`, `5,000+`) and **Min inc** (`Any`, `$50k+`, `$75k+`, `$100k+`) filter pills plus click-to-zoom tract highlighting.
- **Clickable Business Lists:** Click any shaded tract to inspect its Population, Median Income, Count, Score per 1,000 residents, and a scrollable alphabetical list of mapped businesses.
- **Competitor Map Pins (`Show Pins`):** Lazy-loaded dot layer (`pins.json`) with color-coded category markers, hover tooltips, and theme-matched click popups showing business name, category, and county.
- **Radius Check (`1 / 3 / 5 mi`):** Drop a pin anywhere on the map to draw 1-mile, 3-mile, and 5-mile rings, count competitors across tract and county borders using Haversine distance, and list the 25 closest spots.
- **Unified Dark & Light Mode:** Toggle smoothly between dark and light frosted-glass themes across the map tiles, panels, controls, tooltips, and popups.
- **Collapsible Legend & Freshness Stamp:** Retractable **Market Saturation** legend showing the active scale, tract counts, and a live `Data updated` date loaded from `meta.json`.

---

## Coverage Snapshot

| Scope | Tracts | Tracts w/ Income | `All` POIs |
| --- | ---: | ---: | ---: |
| **All Tampa Bay** | 741 | 728 | 5,653 |
| **Hillsborough County** | 335 | 325 | 2,753 |
| **Pinellas County** | 275 | 273 | 2,169 |
| **Pasco County** | 131 | 130 | 731 |

---

## How Data Stays Fresh

A scheduled **GitHub Actions** workflow (`.github/workflows/refresh.yml`) runs `refresh_data.py` on the **1st of every month at 06:00 UTC** (and can be triggered manually anytime under **Actions → Refresh Tampa Bay POI Data → Run workflow**).

It automatically:
- Fetches all 7 OpenStreetMap POI categories (with multi-endpoint fallback and retries)
- Preserves existing category data if a single Overpass query ever hits a transient error
- Refreshes tract-level **Median Household Income** (`B19049_001E`) with safe fallback to existing values
- Rebuilds `hillsborough.json`, `pinellas.json`, `pasco.json`, `pins.json`, and `meta.json` and commits updates to `main`

---

## Data Sources

- **Census Tract Boundaries & Population:** US Census TIGERweb (`tigerWMS_Census2020`, `POP100`)
- **Median Household Income:** ArcGIS Living Atlas ACS Median Income Boundaries (`B19049_001E`)
- **Business Locations & Names:** [OpenStreetMap](https://www.openstreetmap.org/) via the Overpass API
- **Basemaps:** OpenStreetMap standard tiles (Dark Mode styled via CSS filter)

*Note: OpenStreetMap is community-maintained and may occasionally lag on brand-new openings or recent closures.*

---

## Adding a New Business Category

1. Add the category's OpenStreetMap `(key, value)` tags to the `CATEGORIES` dictionary at the top of `refresh_data.py`.
2. *(Optional)* Add a matching dot color and display name to `PIN_COLORS` and `PIN_LABELS` in `index.html`.
3. Run **Actions → Refresh Tampa Bay POI Data → Run workflow** — the dropdown, legend, Top Opportunities, and pins update automatically.

---

## Project Structure

- `index.html` — Lightweight app shell (~52 KB) with Leaflet, filtering, theming, pins, and radius check
- `hillsborough.json` / `pinellas.json` / `pasco.json` — Per-county tract boundaries, population, income, and category stats
- `pins.json` — Compact `[lat, lon, name, county]` competitor pin dataset
- `meta.json` — Last updated date displayed in the legend footer
- `refresh_data.py` — Zero-dependency Python 3 updater for POIs and median income
- `.github/workflows/refresh.yml` — Monthly GitHub Actions auto-refresh workflow
- `Build_Tampa_.py` — Initial multi-county builder script

---

## Roadmap

- ZIP code and neighborhood search with shareable URL parameters
- One-click **Export Top 10** CSV report
- Composite **0–100 Opportunity Score**
- Expansion across additional Florida counties (or statewide via vector tiles)
