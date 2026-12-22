# Invest FGISTP («Сведения ФГИС ТП») Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dedicated FGISTP registry with mock zones, map overlays, package/stop-factor sync — mirror of extracts pattern.

**Architecture:** `InvestFgistpRecord` + `invest_fgistp.py` services; views/templates/menu; hooks from site create, booking, SMEV EGRN apply, SLA refresh. SMEV `isogd` stays stub.

**Tech Stack:** Django, JSON GeoJSON, Yandex Maps 2.1, pytest-django.

## Global Constraints

- Yandex only; no live FGISTP WFS.
- UI label «Сведения ФГИС ТП»; package code `isogd`.
- Migration `0087` after `0086`.
- Do not touch unrelated WIP.

---

### Task 1: Model + migration + service
- [ ] `InvestFgistpRecord` + `auto_fgistp` flag
- [ ] `0087_invest_fgistp.py`
- [ ] `delayu/services/invest_fgistp.py` (lifecycle, mock, import, package, expire)

### Task 2: Wire triggers + views/UI
- [ ] Hooks: site create, book_site, apply_smev, refresh_invest_sla
- [ ] List/detail/request views, URLs, menu, admin, automation label
- [ ] Templates + map `fgistpGeometry` + inbox + site block

### Task 3: Seed + tests
- [ ] `seed_invest_kk` status showcase
- [ ] `test_invest_fgistp.py` + seed assertions
- [ ] Run pytest green
