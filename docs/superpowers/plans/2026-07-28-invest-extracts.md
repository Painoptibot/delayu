# Invest Extracts (выкопировки) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `InvestExtract` registry with lifecycle automation, package/stop-factor sync, mock GeoJSON contours, and Yandex map overlays.

**Architecture:** Domain model + `delayu/services/invest_extracts.py` (same style as SMEV). Views under `views_invest.py`; templates mirror SMEV console. Triggers from site create, booking, SMEV apply, and SLA refresh.

**Tech Stack:** Django models/migrations, JSON GeoJSON, Yandex Maps 2.1, pytest-django.

## Global Constraints

- Yandex Maps only (no OSM/Leaflet).
- No live Rosreestr; mock contour + file upload only.
- SLA MVP: +5 calendar days (not business days).
- Migration `0086_invest_extracts.py` after `0085`.
- Do not touch unrelated WIP (`mixins.py`, expert docs, `.superpowers/sdd/*`).

---

## File map

| File | Role |
|------|------|
| `delayu/models_invest.py` | `InvestExtract` + `DEFAULT_FLAGS["auto_extract"]` |
| `delayu/migrations/0086_invest_extracts.py` | Schema |
| `delayu/services/invest_extracts.py` | Lifecycle, mock, import, package, stop factors |
| `delayu/services/invest_package.py` | Checklist item `extract` |
| `delayu/services/invest_smev.py` | Hook after apply |
| `delayu/services/invest_booking.py` | Hook after book |
| `delayu/services/invest_escalation.py` | Expire on SLA refresh |
| `delayu/views_invest.py` | List/detail/actions, map + inbox + site context |
| `delayu/urls.py`, `delayu/menu.py`, `delayu/admin.py` | Routes, nav, admin |
| `delayu/forms_invest_automation.py` | Flag label |
| `templates/invest/extracts_*.html`, map/site/inbox | UI |
| `delayu/tests/test_invest_extracts.py` | Coverage |

---

### Task 1: Model + migration + failing tests skeleton

- [ ] Add `InvestExtract` with types/statuses/geometry/audit fields
- [ ] Migration 0086
- [ ] Write `test_invest_extracts.py` covering lifecycle, mock, package, expire, import, booking hook

### Task 2: Service layer

- [ ] `ensure_extract_for_site`, `mark_received`, `verify_extract`, `attach_to_package`
- [ ] `generate_mock_contour`, `import_geojson`, `expire_extracts`, stop-factor helpers
- [ ] External MO task when requested (if project linked)

### Task 3: Wire package / flags / triggers

- [ ] `DEFAULT_CHECKLIST` + `auto_extract` flag
- [ ] Hooks: site create, `book_site`, `apply_smev_response`, `refresh_invest_sla`

### Task 4: UI

- [ ] `/invest/extracts/`, detail with actions
- [ ] Site detail block, map polygons, inbox overdue extracts
- [ ] Menu item «Выкопировки»

### Task 5: Verify + commit

- [ ] `pytest delayu/tests/test_invest_extracts.py -q`
- [ ] Commit feature-scoped files only when green
