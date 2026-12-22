# Invest FGISTP document search — design

Date: 2026-07-29  
Branch target: `feature/invest-odysseus-stage2`  
Status: approved and implemented

## Goal

Demo search over **«документы ФГИС ТП»** by address or cadastral number (КН), with attach to invest sites — via dedicated search page **and** site detail entry. Complements existing `InvestFgistpRecord` registry.

User-approved: UI **1 + 3** (standalone `/invest/fgistp/search/` + site-card search). Data source: **mock catalog** (no live portal).

## Scope (v1)

### In
- Model `InvestFgistpDocument` — seedable catalog of TP documents (KK demo)
- Search service: query by address substring and/or cadastral number
- Page `/invest/fgistp/search/` + link from registry
- Site detail: «Найти в ФГИС ТП» with pre-filled КН/address
- Attach selected document → create/update `InvestFgistpRecord` on a site
- Seed docs in `seed_invest_kk`
- Tests

### Out
- Live WFS/WMS/HTML scrape of fgistp.economy.gov.ru
- Official XML/XSD document download
- Full-text search engine (Postgres/Elastic)
- Bulk attach

## Domain model

### `InvestFgistpDocument`

| Field | Notes |
|-------|--------|
| `subsystem` (nullable) | If null — global demo catalog shared; prefer subsystem-scoped for invest-kk |
| `uin` | Mock UIN / external id, unique per subsystem |
| `title` | Document title |
| `level` | `federal` / `regional` / `municipal` |
| `doc_type` | `stp` / `pzz` / `scheme` / `other` |
| `address_text` | Free-text address / territory for search |
| `cadastral_numbers` | JSON list of KN strings (exact + prefixes) |
| `municipality_name` | e.g. «МО Краснодар» |
| `payload` | Extra JSON (zones summary, notes) |
| `geometry` | Optional GeoJSON |
| `is_active` | Soft hide |
| `created_at`, `updated_at` | Audit |

### Search
- Input `q`: if matches KN pattern (`\d{2}:\d{2}:…`) → cadastral mode; else address mode; also try both
- Ranking: exact KN in list > KN prefix > address icontains
- Filters: `level` optional
- Limit ~50 results

### Attach
`attach_fgistp_document(*, document, site, user, project=None)`:
- Creates `InvestFgistpRecord` with `record_type=document` (or `zones` if payload has zones)
- Status `received` (file optional stub)
- Copies `payload`, `geometry`, `geometry_source=mock` or `import`
- Links `external_ids["fgistp_document_id"]`, `external_ids["uin"]`
- Does not auto-verify (curator still verifies → package `isogd`)

If site already has active received/verified/attached for same UIN — return existing / update payload.

## UI

| Surface | Behavior |
|---------|----------|
| `GET/POST /invest/fgistp/search/` | Form q + level; results table; per-row attach (site select if not preselected) |
| Registry `/invest/fgistp/` | Button «Поиск документов» |
| Site detail | Form prefilled with site cadastral + address → search URL with query; attach posts with `site_id` fixed |
| Menu | Optional: same as registry (no extra item) — search reached from registry/site |

## Seed (invest-kk)
6–10 documents covering:
- Krasnodar / Sochi addresses
- KN from seeded sites (`23:43:…`, `23:49:…`)
- Mix of regional/municipal levels
- 2–3 with geometry for map after attach

## Testing
`delayu/tests/test_invest_fgistp_search.py`:
- search by KN returns matching doc
- search by address returns matching doc
- attach creates `InvestFgistpRecord`
- site detail search link / attach with fixed site
- menu/registry link to search (200)

## Migration
`0088_invest_fgistp_documents.py` after `0087`.

## Risks
- Catalog is demo-only; label UI clearly «демо-каталог ФГИС ТП»
- KN formats vary — normalize spaces and case

## Approval
User chose **1+3**. Awaiting OK on this written spec before plan + code.
