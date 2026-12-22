# Invest FGISTP records («Сведения ФГИС ТП») — design

Date: 2026-07-28  
Branch target: `feature/invest-odysseus-stage2`  
Status: approved and implemented

## Goal

Add a first-class **«Сведения ФГИС ТП»** layer for the invest contour: registry + mock lifecycle + map geometry, integrated with sites, packages, inbox, and (optionally later) SMEV `isogd` — without live WFS/WMS to [fgistp.economy.gov.ru](https://fgistp.economy.gov.ru/).

User-approved scope: **demo mock request (1) + map polygons (2)**.  
Architecture choice: **B** — dedicated entity (not only SMEV journal expansion).

## Scope (v1)

### In
- Model `InvestFgistpRecord` linked to `InvestSite` (optional `InvestProject`)
- Status workflow, optional file, validity dates, JSON payload
- GeoJSON storage + Yandex Maps polygon overlay
- GeoJSON/KML import (no draw-on-map editor)
- Auto request / SLA on triggers; stop-factor when missing/expired
- Package checklist item `isogd` sync on verified/attached
- Mock zone generator from site lat/lon + stub payload
- UI: `/invest/fgistp/`, site detail block, map layer, inbox slice
- Flag `auto_fgistp` (default `True`)
- Menu label: **Сведения ФГИС ТП**
- Tests + migration

### Out
- Live GeoServer WFS/WMS to FGISTP
- Official XML/XSD territorial-planning document parse
- Bulk load by subject/RF region
- Interactive polygon editor
- Replacing SMEV console (SMEV `isogd` stays a thin stub channel)

## Domain model

### `InvestFgistpRecord`

| Field | Notes |
|-------|--------|
| `subsystem`, `site`, `project` (nullable) | Tenant + links |
| `record_type` | `zones` / `document` / `objects` / `other` |
| `status` | `draft` → `requested` → `received` → `verified` → `attached` / `rejected` / `expired` |
| `cadastral_number` | Denormalized from site |
| `title`, `document_date`, `valid_until` | Metadata |
| `file` / `document` | Optional upload / `DocumentFile` |
| `payload` | JSON: zone names, document refs, restrictions text |
| `geometry` | GeoJSON Polygon/MultiPolygon |
| `geometry_source` | `upload` / `import` / `mock` / `smev_derived` |
| `requested_at`, `received_at`, `verified_at` | Timestamps |
| `requested_by`, `verified_by` | Users |
| `sla_due_at` | Inbox / escalation |
| `external_ids`, `notes` | Extensibility |
| `created_at`, `updated_at` | Audit |

### Package
Existing checklist code `isogd` («Материалы ИСОГД») is the package mirror for FGISTP v1 (title may stay; UI can show «ФГИС ТП / ИСОГД»).

On record `verified` or `attached` → mark package item `isogd` ATTACHED for linked projects.

### SMEV relationship
- `InvestSmevRequest.Service.ISOGD` remains mock stub in SMEV console.
- Optional later hook: from SMEV ISOGD DONE → `ensure_fgistp_for_site` / `geometry_source=smev_derived`.
- v1 does **not** require that hook to ship.

## Business process

```text
[Site created | Booking | EGRN applied without FGISTP geometry | Package isogd missing]
        → ensure_fgistp_for_site(site) → status=requested, sla_due_at=+5 calendar days
        → optional MO external task / inbox overdue
[Mock generate | Upload file | Import GeoJSON]
        → received (+ geometry/payload)
[Curator verifies]
        → verified → sync package isogd → optional attached
[valid_until passed | SLA overdue while requested]
        → expired / stop factor
```

### Services (`delayu/services/invest_fgistp.py`)
- `ensure_fgistp_for_site(site, *, reason, user, force=False)`
- `mark_fgistp_received(...)`, `verify_fgistp(...)`, `attach_fgistp_to_package(...)`
- `generate_mock_zones(record)` → GeoJSON + payload (`source=mock-fgistp`)
- `import_fgistp_geometry(...)` — reuse patterns from extracts
- `expire_fgistp_records(*, subsystem, now)` — wired into `refresh_invest_sla`
- Stop-factor titles: `ФГИС ТП: отсутствует/просрочена ({cadastral})`

### Triggers
- Site create (if `auto_fgistp`)
- `book_site`
- After SMEV EGRN apply when no map-ready FGISTP geometry for site
- Manual request from site / registry UI

## Map

- Extend `map_points` with `fgistpGeometry` from latest received/verified/attached record with geometry
- Distinct style from extracts (e.g. blue/teal stroke vs green extracts)
- Site detail / record detail mini-map when API key present
- Yandex Maps only

## UI / routes

| Route | Purpose |
|-------|---------|
| `GET /invest/fgistp/` | Registry + filters (status, org) |
| `GET/POST /invest/fgistp/<pk>/` | Detail: request, mock, upload, import, verify |
| `POST /invest/sites/<pk>/fgistp/request/` | Quick request from site |
| Site detail block | List records + request CTA |
| `/invest/sites/map/` | Draw FGISTP polygons |
| Inbox | Overdue requested FGISTP |
| Menu | «Сведения ФГИС ТП» (`M22`) |

Access: existing M22 + invest membership scope (same as extracts/SMEV).

## Automation flags
`InvestAutomationConfig.DEFAULT_FLAGS["auto_fgistp"] = True`  
Label in automation UI: «Авто ФГИС ТП».

## Demo script (Agency)
1. Open site → Request «Сведения ФГИС ТП» → appears in `/invest/fgistp/` as requested  
2. Generate mock zones → polygons on Yandex map  
3. Verify → package item `isogd` attached  
4. Expire / missing → stop factor on project  

## Testing
`delayu/tests/test_invest_fgistp.py`:
- request lifecycle + menu label
- mock zones + map payload
- package `isogd` sync
- stop factor on expire
- GeoJSON import
- booking or SMEV-apply auto trigger (one integration test)
- seed_invest_kk: at least one record per main status (or representative set)

## Migration
`0087_invest_fgistp.py` after `0086_invest_extracts`.

## Seed
Extend `seed_invest_kk` with a small status showcase (similar to extracts), without breaking extract counts.

## Risks / notes
- Naming: product UI «Сведения ФГИС ТП»; package code stays `isogd` for continuity with Приложение 1 / existing checklist.
- SLA: calendar days MVP (+5), same as extracts.
- Live FGISTP WFS is fragile/unofficial — explicitly deferred.

## Approval
User chose **1+2** and architecture **B**. Awaiting OK on this written spec before implementation plan + code.
