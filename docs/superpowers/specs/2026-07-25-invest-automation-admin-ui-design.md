# Design: UI автоматизации инвестконтура (подключения, компоненты, статусы)

**Date:** 2026-07-25  
**Status:** draft for review  
**Scope:** admin UI for Bitrix/СМЭВ automation already backed by `InvestAutomationConfig` and related services

## Goal

Give `invest_admin` and platform admins a first-class UI to configure connections, toggle automation components, edit mappings, and monitor integration status — plus a compact status card on the platform integrations hub.

## Decisions (approved)

| Topic | Choice |
| --- | --- |
| Placement | **D**: operator UI in invest contour + status card in `/integrations/` |
| Controllable surface | Full set: flags, Bitrix connection, field/stage mapping, journal, MO/TP tasks, run automation |
| Who can edit | `invest_admin` **or** `is_platform_admin` / superuser |
| Navigation pattern | Template-style `nav nav-pills` with **separate URLs** (same pattern as integrations `_nav.html`) |

## Out of scope

- Live Bitrix REST client beyond existing sandbox services
- New data models / migrations (reuse current automation models)
- Django `/admin/` redesign (keep ModelAdmin as fallback)
- Changing webhook ingest/push API contracts

## Architecture

```
menu (invest) ──► /invest/automation/* ──► views_invest_automation
                                              │
                                              ├─ InvestAutomationConfig (flags, token, mappings)
                                              ├─ InvestIntegrationEvent (journal)
                                              ├─ InvestExternalTask (MO/TP)
                                              ├─ InvestAutomationRun / collect_metrics
                                              └─ run_scheduled_automation / requeue_dead_letters

/integrations/ hub ──► invest status card ──► link to /invest/automation/
```

No new models. Views call existing services: `ensure_automation_config`, `flag_enabled`, `collect_metrics`, `run_scheduled_automation`, `requeue_dead_letters`.

## URLs and tabs

| Tab | URL name | Path |
| --- | --- | --- |
| Подключение | `invest-automation` | `/invest/automation/` |
| Компоненты | `invest-automation-flags` | `/invest/automation/flags/` |
| Mapping | `invest-automation-mapping` | `/invest/automation/mapping/` |
| Статусы | `invest-automation-status` | `/invest/automation/status/` |

Shared partial: `templates/invest/automation/_nav.html` (`nav nav-pills`, Remix icons).

Menu: item «Автоматизация» under invest template, visible only when user may access automation UI.

## Screens

### Подключение

- Form fields: `bitrix_api_base`, `bitrix_webhook_token`, `contract_version`
- Read-only inbound webhook URL (existing `invest-bitrix-webhook`)
- Badges reflecting inbound / outbound / sandbox from flags
- Actions: Save; Generate sandbox token

### Компоненты

Grouped toggles for all `InvestAutomationConfig.DEFAULT_FLAGS` keys:

- Bitrix: `bitrix_inbound`, `bitrix_outbound`, `bitrix_full_duplex`, `sandbox`
- СМЭВ: `smev_mock`, `smev_live`, `auto_smev`
- Pipeline: `auto_package`, `auto_site_match`, `auto_mo_tasks`, `auto_tp_tasks`, `auto_escalations`, `gate_before_outbound`

Single POST saves merged `flags` JSON (defaults + overrides).

### Mapping

- Editable tables:
  - `field_mapping`: Bitrix field → Delayu attribute (string→string)
  - `stage_mapping`: Bitrix stage id → funnel + project stage (stored as `[funnel, stage]` lists, same as `DEFAULT_STAGE_MAPPING_V1`)
- Action: reset to v1 defaults (`DEFAULT_FIELD_MAPPING_V1` / `DEFAULT_STAGE_MAPPING_V1`)
- Empty keys discarded; invalid rows do not wipe defaults on partial failure

### Статусы

- Metric cards from `collect_metrics`
- Recent `InvestIntegrationEvent` table (channel/status filters)
- Open / overdue `InvestExternalTask` table
- Actions: «Прогнать автоматизацию» → `run_scheduled_automation`; «Перепоставить dead-letter» → `requeue_dead_letters`
- Flash messages + redirect back to status tab

### Platform integrations hub card

When active subsystem `industry_template == invest`:

- Show card: Bitrix/СМЭВ readiness, sandbox flag, error count (24h from invest journal)
- CTA link to `/invest/automation/`

## Access control

Mixin (or helper) used by all automation views:

1. Active membership subsystem must be invest (`industry_template=invest`) — reuse invest subsystem guard
2. Allow if `membership.role.code == "invest_admin"` **or** `is_platform_admin(user)` / `user.is_superuser`
3. Else redirect to `invest-hub` with flash message
4. Menu item uses the same predicate

Platform hub card is display-only; deep edit stays on invest automation URLs.

## Error handling

- Invalid Bitrix URL or empty token while inbound enabled → form errors; do not partially update flags on that POST
- CSRF on all mutating POSTs
- Run / requeue failures → warning message, no 500 to user when service returns controlled result
- Mapping save: strip empty keys; keep previous mapping if request has no valid pairs and was not an explicit clear/reset

## Files to add/change

| Area | Files |
| --- | --- |
| Views | `delayu/views_invest_automation.py` (new) |
| Forms | `delayu/forms_invest_automation.py` (new) |
| Templates | `delayu/templates/invest/automation/_nav.html`, `connection.html`, `flags.html`, `mapping.html`, `status.html` |
| URLs | `delayu/urls.py` |
| Menu | `delayu/menu.py` |
| Hub | `delayu/views_integrations.py` + partial include in `platform/integrations/hub.html` |
| Tests | `delayu/tests/test_invest_automation_ui.py` |

## Testing

- `invest_admin` / platform admin: GET all tabs 200; POST flags/token/mapping persists
- `invest_agency`: no menu item; automation URLs redirect away
- Run button creates `InvestAutomationRun`
- Invest subsystem hub shows status card with link; non-invest hub unchanged

## Success criteria

1. Admin can enable/disable each automation component without Django `/admin/`
2. Bitrix connection fields and mappings editable in-product
3. Status tab shows live journal/tasks/metrics and can trigger scheduled automation
4. Integrations hub surfaces invest automation health with deep link
5. Non-admin invest roles cannot mutate automation settings
