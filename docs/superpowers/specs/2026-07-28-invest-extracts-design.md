# Invest extracts (выкопировки) — design

Date: 2026-07-28  
Branch target: `feature/invest-odysseus-stage2`  
Status: approved and implemented

## Goal

Add a first-class **выкопировки** layer for the invest contour: registry + lifecycle automation + map geometry, integrated with sites, packages, SMEV, and inbox — without a full GIS editor or live Rosreestr gateway.

## Scope (v1)

### In
- Model `InvestExtract` linked to `InvestSite` (optional `InvestProject`)
- Status workflow, file upload, validity dates
- GeoJSON storage + Yandex Maps polygon overlay
- GeoJSON/KML import (no draw-on-map editor)
- Auto tasks / SLA on triggers; stop-factor when missing/expired for linked projects
- Package checklist item `extract`
- Mock contour generator from site lat/lon
- UI: `/invest/extracts/`, site detail block, map layer, inbox slice
- Tests + migration

### Out
- Interactive polygon drawing
- Live Rosreestr / RGIS download of KPТ
- OCR of scans
- Bulk KPТ ingest at scale

## Domain model

### `InvestExtract`

| Field | Notes |
|-------|--------|
| `subsystem`, `site`, `project` (nullable) | Tenant + links |
| `extract_type` | `situational` / `kpt` / `boundary` / `other` |
| `status` | `draft` → `requested` → `received` → `verified` → `attached` / `rejected` / `expired` |
| `cadastral_number` | Denormalized from site (editable override) |
| `title`, `document_date`, `valid_until` | Metadata |
| `file` / `document` | Upload and/or `DocumentFile` FK |
| `geometry` | GeoJSON dict (Polygon/MultiPolygon) |
| `geometry_source` | `upload` / `import` / `mock` / `smev_derived` |
| `requested_at`, `received_at`, `verified_at` | Timestamps |
| `requested_by`, `verified_by` | Users |
| `sla_due_at` | For inbox / escalation |
| `external_ids`, `notes` | Extensibility |
| `created_at`, `updated_at` | Audit |

### Package
Add to `DEFAULT_CHECKLIST`: `("extract", "Выкопировка / ситуационный план", True)`.

On extract `verified` or `attached` → mark package item `extract` ATTACHED for linked projects (same pattern as `egrn_smev`).

## Business process

```text
[Site created | Booking | EGRN applied without geometry | Package missing extract]
        → ensure_extract_request(site) → status=requested, sla_due_at=+5 business days (calendar days MVP)
        → InvestExternalTask or inbox row for MO/agency
[Upload file and/or geometry]
        → received
[Curator verifies]
        → verified → sync package → optional attached
[valid_until passed]
        → expired → stop factor on linked projects
[Missing required extract past SLA]
        → stop factor / inbox overdue
```

### Triggers (services)
- `ensure_extract_for_site(site, *, reason, user)`
- `mark_extract_received(...)`, `verify_extract(...)`, `attach_extract_to_package(...)`
- `expire_extracts(*, now)` (callable from existing SLA refresh or management command)
- `generate_mock_contour(site)` → square/buffer around lat/lon → geometry_source=`mock`
- Hook from: site create, booking (`InvestSiteActionView` / `book_site`), SMEV `apply_smev_response` when no geometry

### Stop factors
Title pattern: `Выкопировка: отсутствует/просрочена ({cadastral})`  
Status: `BLOCKING` until extract verified/attached or manually resolved.

## Map

- Extend `map_points` / site map payload with optional `extractGeometry` (GeoJSON) from latest verified/attached extract
- Site detail: mini map or link to map filtered by site
- Import endpoint/form: GeoJSON or KML → store as GeoJSON (KML via simple parser or reject multi-layer MVP with clear error)

Yandex Maps only (no OSM/Leaflet).

## UI / routes

| Route | Purpose |
|-------|---------|
| `GET/POST /invest/extracts/` | Registry + filters |
| `GET/POST /invest/extracts/<pk>/` | Detail: status actions, upload, import geometry, mock contour |
| Site detail block | List extracts, quick upload, request |
| `/invest/sites/map/` | Draw polygons from extracts |
| Inbox | Overdue / requested extracts |
| Package UI | Item `extract` |

Access: existing M22 + invest roles (view all scoped; change for agency/dept/mo/admin per membership).

## Automation flags
Optional `InvestAutomationConfig.flags["auto_extract"]` default `True` (mirror `auto_smev`).

## Demo script (Agency)
1. Open site → Request extract → appears in `/invest/extracts/` as requested  
2. Generate mock contour → see polygon on Yandex map  
3. Upload PDF → verify → package item turns attached  
4. Expire / missing → stop factor on project  

## Testing
`delayu/tests/test_invest_extracts.py`:
- create/request lifecycle
- mock contour + map payload contains geometry
- package item sync
- stop factor on expire/missing
- GeoJSON import happy path
- auto trigger from booking or SMEV apply (one integration test)

## Migration
`0086_invest_extracts.py` after `0085_invest_smev_enterprise`.

## Risks / notes
- Business-day SLA: MVP uses calendar days (+5); document as such
- KML support: best-effort; complex KML may need follow-up
- Large GeoJSON: cap size in form validation (~1–2 MB)

## Approval
User chose approach **2** (entity + process + map). Awaiting OK on this written spec before implementation plan + code.
