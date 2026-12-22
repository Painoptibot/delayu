# Invest FGISTP document search — Implementation Plan

> **For agentic workers:** Use executing-plans / implement task-by-task.

**Goal:** Demo catalog search by address/KN + attach to sites (standalone page + site detail).

**Architecture:** `InvestFgistpDocument` + `search_fgistp_documents` / `attach_fgistp_document` in `invest_fgistp.py`; views at `/invest/fgistp/search/`; seed in `seed_invest_kk`.

## Tasks
- [ ] Model + migration 0088
- [ ] Search/attach service functions
- [ ] Views/URLs/templates + site detail + registry link
- [ ] Seed + tests + migrate/run
