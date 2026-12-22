# Invest MNP genplan map layers (WMS + WFS) — design

Date: 2026-07-29  
Branch target: `feature/invest-odysseus-stage2`  
Status: approved (chat) — implementing

## Goal

Add toggleable **Генплан (МНП)** layers on `/invest/sites/map/`: **raster WMS** and **vector WFS**, proxied through Django to `mnp.economy.gov.ru` GeoServer. External viewer link preserved.

User choice: **A + vector** (both raster and vector).

## Scope

### In
- Proxy endpoints for WMS GetMap and WFS GetFeature (bbox-scoped)
- Yandex Maps toggles: «Генплан · растр», «Генплан · вектор»
- Debounced WFS reload on map move
- Settings / automation options for URL, layer names, timeout, max features
- Graceful error toast; site points/extracts/fgistp unaffected
- Link to https://mnp.economy.gov.ru/geo/geomnp/viewapp/index.html
- Tests with mocked upstream

### Out
- Full offline tile cache
- Subject/RF picker UI
- Editing MNP geometry
- Replacing Yandex basemap with MNP basemap

## Endpoints

| Route | Role |
|-------|------|
| `GET /invest/maps/mnp-wms/` | Proxy WMS GetMap → image/png |
| `GET /invest/maps/mnp-wfs/` | Proxy WFS GetFeature → GeoJSON |

Auth: invest membership + M22 view.

## Defaults
- WMS base: `https://mnp.economy.gov.ru/geoserver/min_eco_test/wms`
- WMS layers: try `documents_utv_by_region_by_year` (configurable)
- WFS typeNames: `min_eco_test:geo_db_data_fgistp_pol` (+ optional lin), configurable
- Timeout ~12s, WFS MAXFEATURES 300
- Layers off by default

## UI
Layer panel on sites map; both toggles independent.
