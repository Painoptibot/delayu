# Invest Automation Admin UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add in-product admin UI for invest automation: connection, component flags, field/stage mapping, status/journal/tasks, plus a status card on the platform integrations hub.

**Architecture:** New invest views under `/invest/automation/*` with template-style `nav nav-pills` (separate URLs). Reuse `InvestAutomationConfig` and existing services (`ensure_automation_config`, `collect_metrics`, `run_scheduled_automation`, `requeue_dead_letters`). Access: `invest_admin` or platform admin / superuser. No new models.

**Tech Stack:** Django CBVs, Django forms + BootstrapFormMixin patterns, pytest-django, existing Vuexy/Bootstrap templates (`nav nav-pills`).

**Spec:** `docs/superpowers/specs/2026-07-25-invest-automation-admin-ui-design.md`

## Global Constraints

- No new models or migrations for this feature.
- Tabs use separate URLs + `nav nav-pills` like `delayu/templates/platform/integrations/_nav.html` (not Bootstrap JS tabs).
- Edit access only for `invest_admin` **or** `is_platform_admin(user)` / `user.is_superuser`.
- Non-admins: redirect to `invest-hub` with flash; menu item hidden.
- Persist via existing `InvestAutomationConfig` fields: `flags`, `bitrix_api_base`, `bitrix_webhook_token`, `contract_version`, `field_mapping`, `stage_mapping`.
- Stage mapping values stored as `[funnel, stage]` lists (same as `DEFAULT_STAGE_MAPPING_V1`).
- Follow invest patterns: `InvestSubsystemMixin`, `ModulePermissionMixin`, `module_code = "M22"`.
- Commits after each task; English conventional messages (`feat:`, `test:`).
- Do not push unless user asks.

## File map

| File | Responsibility |
|------|----------------|
| `delayu/services/invest_automation_access.py` | `user_can_manage_invest_automation(user, membership) -> bool` |
| `delayu/forms_invest_automation.py` | Connection / flags / mapping forms |
| `delayu/views_invest_automation.py` | Tab views + POST actions |
| `delayu/urls.py` | `/invest/automation/...` routes |
| `delayu/menu.py` | Menu item + optional `role_codes` filter |
| `delayu/views_integrations.py` | Hub context for invest card |
| `delayu/templates/invest/automation/_nav.html` | Pills nav |
| `delayu/templates/invest/automation/connection.html` | Connection tab |
| `delayu/templates/invest/automation/flags.html` | Flags tab |
| `delayu/templates/invest/automation/mapping.html` | Mapping tab |
| `delayu/templates/invest/automation/status.html` | Status tab |
| `delayu/templates/platform/integrations/_invest_automation_card.html` | Hub card partial |
| `delayu/templates/platform/integrations/hub.html` | Include card |
| `delayu/tests/test_invest_automation_ui.py` | Access + CRUD + hub tests |

---

### Task 1: Access helper

**Files:**
- Create: `delayu/services/invest_automation_access.py`
- Test: `delayu/tests/test_invest_automation_ui.py`

**Interfaces:**
- Consumes: `delayu.services.scope.is_platform_admin`, membership with `.role.code` and `.user`
- Produces: `user_can_manage_invest_automation(user, membership) -> bool`

- [ ] **Step 1: Write the failing tests**

```python
# delayu/tests/test_invest_automation_ui.py
import pytest
from django.contrib.auth import get_user_model

from delayu.models import ModuleCatalog, Organization, Role, RoleModulePermission, Subsystem, SubsystemMembership, SubsystemModule
from delayu.services.invest_automation_access import user_can_manage_invest_automation
from delayu.services.invest_roles import perm_for_role

User = get_user_model()


@pytest.fixture
def invest_roles_ctx(db):
    sub = Subsystem.objects.create(
        code="inv-ui", name="Invest UI", industry_template="invest", status="active"
    )
    module = ModuleCatalog.objects.create(code="M22", name="Инвестпроекты")
    SubsystemModule.objects.create(subsystem=sub, module=module, enabled=True)
    org = Organization.objects.create(subsystem=sub, code="dept", name="Dept")
    roles = {}
    for code, name in [
        ("invest_admin", "Admin"),
        ("invest_agency", "Agency"),
    ]:
        role = Role.objects.create(subsystem=sub, code=code, name=name)
        RoleModulePermission.objects.create(role=role, module=module, **perm_for_role(code, "M22"))
        roles[code] = role
    return {"sub": sub, "org": org, "roles": roles, "module": module}


def _member(ctx, username, role_code, *, platform_admin=False):
    user = User.objects.create_user(username, password="x")
    if platform_admin:
        from delayu.models_business import UserProfile
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.is_platform_admin = True
        profile.save(update_fields=["is_platform_admin"])
    membership = SubsystemMembership.objects.create(
        user=user,
        subsystem=ctx["sub"],
        organization=ctx["org"],
        role=ctx["roles"][role_code],
        is_default=True,
    )
    return user, membership


@pytest.mark.django_db
def test_access_invest_admin_allowed(invest_roles_ctx):
    user, membership = _member(invest_roles_ctx, "adm", "invest_admin")
    assert user_can_manage_invest_automation(user, membership) is True


@pytest.mark.django_db
def test_access_agency_denied(invest_roles_ctx):
    user, membership = _member(invest_roles_ctx, "ag", "invest_agency")
    assert user_can_manage_invest_automation(user, membership) is False


@pytest.mark.django_db
def test_access_platform_admin_allowed(invest_roles_ctx):
    user, membership = _member(invest_roles_ctx, "padm", "invest_agency", platform_admin=True)
    assert user_can_manage_invest_automation(user, membership) is True


@pytest.mark.django_db
def test_access_superuser_allowed(invest_roles_ctx):
    user, membership = _member(invest_roles_ctx, "su", "invest_agency")
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    assert user_can_manage_invest_automation(user, membership) is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest delayu/tests/test_invest_automation_ui.py::test_access_invest_admin_allowed delayu/tests/test_invest_automation_ui.py::test_access_agency_denied -v`

Expected: FAIL with `ModuleNotFoundError` or `ImportError` for `invest_automation_access`

- [ ] **Step 3: Implement helper**

```python
# delayu/services/invest_automation_access.py
"""Who may manage invest automation UI (connection/flags/mapping/status)."""
from __future__ import annotations

from delayu.services.scope import is_platform_admin


def user_can_manage_invest_automation(user, membership) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    role = getattr(membership, "role", None)
    return bool(role and role.code == "invest_admin")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k access -v`

Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add delayu/services/invest_automation_access.py delayu/tests/test_invest_automation_ui.py
git commit -m "feat(invest): add automation admin access helper"
```

---

### Task 2: Forms (connection, flags, mapping)

**Files:**
- Create: `delayu/forms_invest_automation.py`
- Modify: `delayu/tests/test_invest_automation_ui.py`

**Interfaces:**
- Consumes: `InvestAutomationConfig`, `DEFAULT_FIELD_MAPPING_V1`, `DEFAULT_STAGE_MAPPING_V1`
- Produces:
  - `InvestAutomationConnectionForm` (ModelForm)
  - `InvestAutomationFlagsForm` (non-model; builds booleans from `DEFAULT_FLAGS`)
  - `InvestAutomationMappingForm` (char fields for serialized rows; `cleaned_field_mapping()`, `cleaned_stage_mapping()`)

- [ ] **Step 1: Write failing form tests**

```python
# append to delayu/tests/test_invest_automation_ui.py
from delayu.forms_invest_automation import (
    InvestAutomationConnectionForm,
    InvestAutomationFlagsForm,
    InvestAutomationMappingForm,
)
from delayu.services.invest_flags import ensure_automation_config


@pytest.mark.django_db
def test_connection_form_requires_token_when_inbound(invest_roles_ctx):
    cfg = ensure_automation_config(invest_roles_ctx["sub"])
    cfg.flags = {**cfg.get_flags(), "bitrix_inbound": True}
    cfg.bitrix_webhook_token = ""
    cfg.save()
    form = InvestAutomationConnectionForm(
        data={
            "bitrix_api_base": "https://example.bitrix24.ru/rest/",
            "bitrix_webhook_token": "",
            "contract_version": "v1",
        },
        instance=cfg,
    )
    assert form.is_valid() is False
    assert "bitrix_webhook_token" in form.errors


@pytest.mark.django_db
def test_flags_form_roundtrip(invest_roles_ctx):
    cfg = ensure_automation_config(invest_roles_ctx["sub"])
    form = InvestAutomationFlagsForm(
        data={"bitrix_inbound": "on", "sandbox": "on"},
        initial_flags=cfg.get_flags(),
    )
    assert form.is_valid()
    flags = form.cleaned_flags()
    assert flags["bitrix_inbound"] is True
    assert flags["sandbox"] is True
    assert flags["auto_smev"] is False  # unchecked checkbox


@pytest.mark.django_db
def test_mapping_form_parses_stage_pairs(invest_roles_ctx):
    form = InvestAutomationMappingForm(
        data={
            "field_rows": "TITLE=name\nUF_INVESTOR=investor_name",
            "stage_rows": "NEW=attraction/lead\nSUPPORT=support/accepted",
        }
    )
    assert form.is_valid()
    assert form.cleaned_field_mapping()["TITLE"] == "name"
    assert form.cleaned_stage_mapping()["NEW"] == ["attraction", "lead"]
```

- [ ] **Step 2: Run to verify fail**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k form -v`

Expected: FAIL import / missing forms

- [ ] **Step 3: Implement forms**

```python
# delayu/forms_invest_automation.py
from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from delayu.forms import BOOTSTRAP, BootstrapFormMixin
from delayu.models_invest import InvestAutomationConfig
from delayu.services.invest_flags import DEFAULT_FIELD_MAPPING_V1, DEFAULT_STAGE_MAPPING_V1


FLAG_LABELS = {
    "bitrix_inbound": "Bitrix inbound (webhook)",
    "bitrix_outbound": "Bitrix outbound push",
    "bitrix_full_duplex": "Full duplex",
    "smev_mock": "СМЭВ mock",
    "smev_live": "СМЭВ live",
    "auto_package": "Авто-пакет",
    "auto_smev": "Авто СМЭВ",
    "auto_site_match": "Авто-подбор площадок",
    "auto_mo_tasks": "Авто-задачи МО",
    "auto_tp_tasks": "Авто-задачи ТП",
    "auto_escalations": "Эскалации SLA",
    "gate_before_outbound": "Gate перед outbound",
    "sandbox": "Sandbox",
}


class InvestAutomationConnectionForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = InvestAutomationConfig
        fields = ("bitrix_api_base", "bitrix_webhook_token", "contract_version")

    def clean_bitrix_webhook_token(self):
        token = (self.cleaned_data.get("bitrix_webhook_token") or "").strip()
        flags = self.instance.get_flags() if self.instance and self.instance.pk else dict(
            InvestAutomationConfig.DEFAULT_FLAGS
        )
        if flags.get("bitrix_inbound") and not token:
            raise ValidationError("Токен обязателен при включённом bitrix_inbound.")
        return token


class InvestAutomationFlagsForm(forms.Form):
    def __init__(self, *args, initial_flags=None, **kwargs):
        super().__init__(*args, **kwargs)
        flags = dict(InvestAutomationConfig.DEFAULT_FLAGS)
        flags.update(initial_flags or {})
        for key, label in FLAG_LABELS.items():
            self.fields[key] = forms.BooleanField(
                required=False,
                label=label,
                initial=bool(flags.get(key, False)),
                widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
            )

    def cleaned_flags(self) -> dict:
        out = dict(InvestAutomationConfig.DEFAULT_FLAGS)
        for key in FLAG_LABELS:
            out[key] = bool(self.cleaned_data.get(key))
        return out


class InvestAutomationMappingForm(forms.Form):
    field_rows = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": BOOTSTRAP, "rows": 10}),
        help_text="По одной строке: BITRIX_FIELD=delayu_attr",
    )
    stage_rows = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": BOOTSTRAP, "rows": 8}),
        help_text="По одной строке: STAGE_ID=funnel/stage",
    )

    @staticmethod
    def serialize_field_mapping(mapping: dict) -> str:
        return "\n".join(f"{k}={v}" for k, v in (mapping or {}).items())

    @staticmethod
    def serialize_stage_mapping(mapping: dict) -> str:
        lines = []
        for k, v in (mapping or {}).items():
            if isinstance(v, (list, tuple)) and len(v) >= 2:
                lines.append(f"{k}={v[0]}/{v[1]}")
            else:
                lines.append(f"{k}={v}")
        return "\n".join(lines)

    def cleaned_field_mapping(self) -> dict:
        result = {}
        for line in (self.cleaned_data.get("field_rows") or "").splitlines():
            line = line.strip()
            if not line or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key, val = key.strip(), val.strip()
            if key and val:
                result[key] = val
        return result

    def cleaned_stage_mapping(self) -> dict:
        result = {}
        for line in (self.cleaned_data.get("stage_rows") or "").splitlines():
            line = line.strip()
            if not line or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key, val = key.strip(), val.strip()
            if not key or not val:
                continue
            if "/" not in val:
                continue
            funnel, stage = val.split("/", 1)
            funnel, stage = funnel.strip(), stage.strip()
            if funnel and stage:
                result[key] = [funnel, stage]
        return result

    @classmethod
    def from_config(cls, cfg: InvestAutomationConfig):
        return cls(
            initial={
                "field_rows": cls.serialize_field_mapping(
                    cfg.field_mapping or DEFAULT_FIELD_MAPPING_V1
                ),
                "stage_rows": cls.serialize_stage_mapping(
                    cfg.stage_mapping or DEFAULT_STAGE_MAPPING_V1
                ),
            }
        )
```

- [ ] **Step 4: Run form tests**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k form -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add delayu/forms_invest_automation.py delayu/tests/test_invest_automation_ui.py
git commit -m "feat(invest): add automation connection/flags/mapping forms"
```

---

### Task 3: Mixin + connection tab (view, URL, templates)

**Files:**
- Create: `delayu/views_invest_automation.py`
- Create: `delayu/templates/invest/automation/_nav.html`
- Create: `delayu/templates/invest/automation/connection.html`
- Modify: `delayu/urls.py` (import + 4 paths; status/flags/mapping stubs can 404 until later tasks — prefer register all four names pointing to placeholder or only connection first)
- Modify: `delayu/tests/test_invest_automation_ui.py`

**Interfaces:**
- Consumes: `InvestSubsystemMixin`, `ModulePermissionMixin`, `user_can_manage_invest_automation`, `ensure_automation_config`, `InvestAutomationConnectionForm`
- Produces: URL names `invest-automation`, `invest-automation-flags`, `invest-automation-mapping`, `invest-automation-status`; view `InvestAutomationConnectionView`

- [ ] **Step 1: Write failing HTTP tests for connection + denied agency**

```python
from django.urls import reverse
from delayu.services.invest_flags import ensure_automation_config


@pytest.mark.django_db
def test_connection_get_ok_for_admin(client, invest_roles_ctx):
    user, _ = _member(invest_roles_ctx, "adm2", "invest_admin")
    ensure_automation_config(invest_roles_ctx["sub"])
    client.force_login(user)
    resp = client.get(reverse("invest-automation"))
    assert resp.status_code == 200
    assert b"bitrix" in resp.content.lower() or "Bitrix".encode() in resp.content


@pytest.mark.django_db
def test_connection_denied_for_agency(client, invest_roles_ctx):
    user, _ = _member(invest_roles_ctx, "ag2", "invest_agency")
    client.force_login(user)
    resp = client.get(reverse("invest-automation"))
    assert resp.status_code in (302, 403)


@pytest.mark.django_db
def test_connection_post_saves_token(client, invest_roles_ctx):
    user, _ = _member(invest_roles_ctx, "adm3", "invest_admin")
    cfg = ensure_automation_config(invest_roles_ctx["sub"])
    client.force_login(user)
    resp = client.post(
        reverse("invest-automation"),
        {
            "bitrix_api_base": "https://crm.example/rest/",
            "bitrix_webhook_token": "tok-demo-1",
            "contract_version": "v1",
        },
    )
    assert resp.status_code == 302
    cfg.refresh_from_db()
    assert cfg.bitrix_webhook_token == "tok-demo-1"
```

- [ ] **Step 2: Run to verify fail**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k connection -v`

Expected: FAIL (`NoReverseMatch` or 404)

- [ ] **Step 3: Implement mixin, connection view, nav, template, URLs**

In `delayu/views_invest_automation.py`:

```python
import secrets

from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse
from django.views.generic import TemplateView, View

from delayu.forms_invest_automation import InvestAutomationConnectionForm
from delayu.mixins import ModulePermissionMixin
from delayu.services.invest_automation_access import user_can_manage_invest_automation
from delayu.services.invest_flags import ensure_automation_config
from delayu.views_invest import InvestSubsystemMixin


class InvestAutomationAdminMixin(InvestSubsystemMixin, ModulePermissionMixin):
    module_code = "M22"
    automation_tab = "connection"

    def dispatch(self, request, *args, **kwargs):
        # InvestSubsystemMixin sets membership; call parent after auth/invest checks
        response = super().dispatch(request, *args, **kwargs)
        # If parent already returned redirect/response before get/post, return it
        if not hasattr(self, "_invest_membership"):
            return response
        if not user_can_manage_invest_automation(request.user, self._invest_membership):
            messages.error(request, "Управление автоматизацией доступно администратору инвестконтура.")
            return redirect("invest-hub")
        return response

    def get_config(self):
        return ensure_automation_config(self.get_subsystem())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        cfg = self.get_config()
        ctx["page_title"] = "Автоматизация"
        ctx["automation_tab"] = self.automation_tab
        ctx["config"] = cfg
        ctx["flags"] = cfg.get_flags()
        ctx["webhook_url"] = self.request.build_absolute_uri(reverse("invest-bitrix-webhook"))
        return ctx


class InvestAutomationConnectionView(InvestAutomationAdminMixin, TemplateView):
    template_name = "invest/automation/connection.html"
    automation_tab = "connection"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        cfg = ctx["config"]
        ctx["form"] = InvestAutomationConnectionForm(instance=cfg)
        return ctx

    def post(self, request, *args, **kwargs):
        cfg = self.get_config()
        if request.POST.get("action") == "generate_token":
            cfg.bitrix_webhook_token = f"invest-{cfg.subsystem.code}-{secrets.token_urlsafe(12)}"
            cfg.save(update_fields=["bitrix_webhook_token", "updated_at"])
            messages.success(request, "Токен сгенерирован.")
            return redirect("invest-automation")
        form = InvestAutomationConnectionForm(request.POST, instance=cfg)
        if form.is_valid():
            form.save()
            messages.success(request, "Подключение сохранено.")
            return redirect("invest-automation")
        ctx = self.get_context_data()
        ctx["form"] = form
        return self.render_to_response(ctx)
```

**Important:** Fix mixin order carefully so access check runs after invest subsystem validation. Prefer:

```python
def dispatch(self, request, *args, **kwargs):
    if not request.user.is_authenticated:
        return self.handle_no_permission()
    from delayu.services.access import get_membership_or_403
    from delayu.models import Subsystem
    membership = get_membership_or_403(request)
    if membership.subsystem.industry_template != "invest" or membership.subsystem.status != Subsystem.Status.ACTIVE:
        messages.error(request, "Раздел доступен только в активном инвестконтуре. Переключите контур.")
        return redirect("platform-home")
    self._invest_membership = membership
    if not user_can_manage_invest_automation(request.user, membership):
        messages.error(request, "Управление автоматизацией доступно администратору инвестконтура.")
        return redirect("invest-hub")
    return ModulePermissionMixin.dispatch(self, request, *args, **kwargs)
```

`_nav.html`:

```html
<div class="nav-align-top mb-4">
  <ul class="nav nav-pills flex-column flex-md-row flex-wrap mb-0 gap-2">
    <li class="nav-item">
      <a class="nav-link{% if automation_tab == 'connection' %} active{% endif %}" href="{% url 'invest-automation' %}">
        <i class="icon-base ri ri-plug-line icon-sm me-2"></i>Подключение
      </a>
    </li>
    <li class="nav-item">
      <a class="nav-link{% if automation_tab == 'flags' %} active{% endif %}" href="{% url 'invest-automation-flags' %}">
        <i class="icon-base ri ri-toggle-line icon-sm me-2"></i>Компоненты
      </a>
    </li>
    <li class="nav-item">
      <a class="nav-link{% if automation_tab == 'mapping' %} active{% endif %}" href="{% url 'invest-automation-mapping' %}">
        <i class="icon-base ri ri-arrow-left-right-line icon-sm me-2"></i>Mapping
      </a>
    </li>
    <li class="nav-item">
      <a class="nav-link{% if automation_tab == 'status' %} active{% endif %}" href="{% url 'invest-automation-status' %}">
        <i class="icon-base ri ri-pulse-line icon-sm me-2"></i>Статусы
      </a>
    </li>
  </ul>
</div>
```

`connection.html`: extend `layout_path`, include `_nav.html`, show badges for inbound/outbound/sandbox, form fields, Save button, secondary button `action=generate_token`.

URLs (near other invest paths):

```python
from delayu import views_invest_automation
# ...
path("invest/automation/", views_invest_automation.InvestAutomationConnectionView.as_view(), name="invest-automation"),
path("invest/automation/flags/", views_invest_automation.InvestAutomationFlagsView.as_view(), name="invest-automation-flags"),
path("invest/automation/mapping/", views_invest_automation.InvestAutomationMappingView.as_view(), name="invest-automation-mapping"),
path("invest/automation/status/", views_invest_automation.InvestAutomationStatusView.as_view(), name="invest-automation-status"),
```

For this task, add stub TemplateViews for flags/mapping/status that reuse the mixin and empty templates so `_nav` links resolve; fill in Tasks 4–6.

- [ ] **Step 4: Run connection tests**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k connection -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add delayu/views_invest_automation.py delayu/urls.py delayu/templates/invest/automation delayu/tests/test_invest_automation_ui.py
git commit -m "feat(invest): add automation connection tab UI"
```

---

### Task 4: Flags tab

**Files:**
- Modify: `delayu/views_invest_automation.py`
- Create: `delayu/templates/invest/automation/flags.html`
- Modify: `delayu/tests/test_invest_automation_ui.py`

**Interfaces:**
- Consumes: `InvestAutomationFlagsForm`, `InvestAutomationAdminMixin`
- Produces: `InvestAutomationFlagsView` saving `cfg.flags`

- [ ] **Step 1: Failing test**

```python
@pytest.mark.django_db
def test_flags_post_persists(client, invest_roles_ctx):
    user, _ = _member(invest_roles_ctx, "adm4", "invest_admin")
    cfg = ensure_automation_config(invest_roles_ctx["sub"])
    client.force_login(user)
    resp = client.post(
        reverse("invest-automation-flags"),
        {"bitrix_inbound": "on", "sandbox": "on", "auto_package": "on"},
    )
    assert resp.status_code == 302
    cfg.refresh_from_db()
    flags = cfg.get_flags()
    assert flags["bitrix_inbound"] is True
    assert flags["sandbox"] is True
    assert flags["auto_smev"] is False
```

- [ ] **Step 2: Run fail**

Run: `pytest delayu/tests/test_invest_automation_ui.py::test_flags_post_persists -v`

Expected: FAIL (stub does not save)

- [ ] **Step 3: Implement FlagsView + template**

```python
class InvestAutomationFlagsView(InvestAutomationAdminMixin, TemplateView):
    template_name = "invest/automation/flags.html"
    automation_tab = "flags"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["form"] = InvestAutomationFlagsForm(initial_flags=ctx["flags"])
        return ctx

    def post(self, request, *args, **kwargs):
        cfg = self.get_config()
        form = InvestAutomationFlagsForm(request.POST, initial_flags=cfg.get_flags())
        if form.is_valid():
            cfg.flags = form.cleaned_flags()
            cfg.save(update_fields=["flags", "updated_at"])
            messages.success(request, "Компоненты сохранены.")
            return redirect("invest-automation-flags")
        ctx = self.get_context_data()
        ctx["form"] = form
        return self.render_to_response(ctx)
```

Template: groups checkboxes under headings Bitrix / СМЭВ / Пайплайн using `form` fields; submit «Сохранить».

- [ ] **Step 4: Run pass**

Run: `pytest delayu/tests/test_invest_automation_ui.py::test_flags_post_persists -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add delayu/views_invest_automation.py delayu/templates/invest/automation/flags.html delayu/tests/test_invest_automation_ui.py
git commit -m "feat(invest): add automation component flags tab"
```

---

### Task 5: Mapping tab

**Files:**
- Modify: `delayu/views_invest_automation.py`
- Create: `delayu/templates/invest/automation/mapping.html`
- Modify: `delayu/tests/test_invest_automation_ui.py`

**Interfaces:**
- Consumes: `InvestAutomationMappingForm`, defaults from `invest_flags`
- Produces: `InvestAutomationMappingView` with save + reset actions

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.django_db
def test_mapping_post_saves(client, invest_roles_ctx):
    user, _ = _member(invest_roles_ctx, "adm5", "invest_admin")
    cfg = ensure_automation_config(invest_roles_ctx["sub"])
    client.force_login(user)
    resp = client.post(
        reverse("invest-automation-mapping"),
        {
            "action": "save",
            "field_rows": "TITLE=name\nUF_X=investor_name",
            "stage_rows": "NEW=attraction/lead",
        },
    )
    assert resp.status_code == 302
    cfg.refresh_from_db()
    assert cfg.field_mapping["UF_X"] == "investor_name"
    assert cfg.stage_mapping["NEW"] == ["attraction", "lead"]


@pytest.mark.django_db
def test_mapping_reset_defaults(client, invest_roles_ctx):
    from delayu.services.invest_flags import DEFAULT_FIELD_MAPPING_V1
    user, _ = _member(invest_roles_ctx, "adm6", "invest_admin")
    cfg = ensure_automation_config(invest_roles_ctx["sub"])
    cfg.field_mapping = {"X": "y"}
    cfg.save(update_fields=["field_mapping"])
    client.force_login(user)
    resp = client.post(reverse("invest-automation-mapping"), {"action": "reset"})
    assert resp.status_code == 302
    cfg.refresh_from_db()
    assert cfg.field_mapping == DEFAULT_FIELD_MAPPING_V1
```

- [ ] **Step 2: Run fail**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k mapping -v`

Expected: FAIL

- [ ] **Step 3: Implement MappingView + template**

```python
from delayu.forms_invest_automation import InvestAutomationMappingForm
from delayu.services.invest_flags import DEFAULT_FIELD_MAPPING_V1, DEFAULT_STAGE_MAPPING_V1

class InvestAutomationMappingView(InvestAutomationAdminMixin, TemplateView):
    template_name = "invest/automation/mapping.html"
    automation_tab = "mapping"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["form"] = InvestAutomationMappingForm.from_config(ctx["config"])
        return ctx

    def post(self, request, *args, **kwargs):
        cfg = self.get_config()
        if request.POST.get("action") == "reset":
            cfg.field_mapping = dict(DEFAULT_FIELD_MAPPING_V1)
            cfg.stage_mapping = {k: list(v) for k, v in DEFAULT_STAGE_MAPPING_V1.items()}
            cfg.save(update_fields=["field_mapping", "stage_mapping", "updated_at"])
            messages.success(request, "Mapping сброшен к v1.")
            return redirect("invest-automation-mapping")
        form = InvestAutomationMappingForm(request.POST)
        if form.is_valid():
            fields = form.cleaned_field_mapping()
            stages = form.cleaned_stage_mapping()
            if not fields and not stages:
                messages.warning(request, "Пустой mapping не сохранён — используйте сброс к defaults.")
                return redirect("invest-automation-mapping")
            if fields:
                cfg.field_mapping = fields
            if stages:
                cfg.stage_mapping = stages
            cfg.save(update_fields=["field_mapping", "stage_mapping", "updated_at"])
            messages.success(request, "Mapping сохранён.")
            return redirect("invest-automation-mapping")
        ctx = self.get_context_data()
        ctx["form"] = form
        return self.render_to_response(ctx)
```

- [ ] **Step 4: Run pass + commit**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k mapping -v`

```bash
git add delayu/views_invest_automation.py delayu/templates/invest/automation/mapping.html delayu/tests/test_invest_automation_ui.py
git commit -m "feat(invest): add automation mapping tab"
```

---

### Task 6: Status tab (metrics, journal, tasks, run, requeue)

**Files:**
- Modify: `delayu/views_invest_automation.py`
- Create: `delayu/templates/invest/automation/status.html`
- Modify: `delayu/tests/test_invest_automation_ui.py`

**Interfaces:**
- Consumes: `collect_metrics`, `run_scheduled_automation`, `requeue_dead_letters`, `InvestIntegrationEvent`, `InvestExternalTask`, `InvestAutomationRun`
- Produces: `InvestAutomationStatusView` with POST actions `run` / `requeue_dead`

- [ ] **Step 1: Failing tests**

```python
from delayu.models_invest import InvestAutomationRun, InvestIntegrationEvent


@pytest.mark.django_db
def test_status_get_ok(client, invest_roles_ctx):
    user, _ = _member(invest_roles_ctx, "adm7", "invest_admin")
    ensure_automation_config(invest_roles_ctx["sub"])
    client.force_login(user)
    assert client.get(reverse("invest-automation-status")).status_code == 200


@pytest.mark.django_db
def test_status_run_creates_automation_run(client, invest_roles_ctx):
    user, _ = _member(invest_roles_ctx, "adm8", "invest_admin")
    ensure_automation_config(invest_roles_ctx["sub"])
    client.force_login(user)
    before = InvestAutomationRun.objects.filter(subsystem=invest_roles_ctx["sub"]).count()
    resp = client.post(reverse("invest-automation-status"), {"action": "run"})
    assert resp.status_code == 302
    after = InvestAutomationRun.objects.filter(subsystem=invest_roles_ctx["sub"]).count()
    assert after == before + 1


@pytest.mark.django_db
def test_status_requeue_dead(client, invest_roles_ctx):
    user, _ = _member(invest_roles_ctx, "adm9", "invest_admin")
    ensure_automation_config(invest_roles_ctx["sub"])
    InvestIntegrationEvent.objects.create(
        subsystem=invest_roles_ctx["sub"],
        direction=InvestIntegrationEvent.Direction.IN,
        channel=InvestIntegrationEvent.Channel.BITRIX,
        status=InvestIntegrationEvent.Status.DEAD,
        correlation_id="c1",
        event_type="deal.upsert",
        retries=3,
        max_retries=3,
    )
    client.force_login(user)
    resp = client.post(reverse("invest-automation-status"), {"action": "requeue_dead"})
    assert resp.status_code == 302
    ev = InvestIntegrationEvent.objects.get(correlation_id="c1")
    assert ev.status == InvestIntegrationEvent.Status.QUEUED
```

- [ ] **Step 2: Run fail**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k status -v`

Expected: FAIL

- [ ] **Step 3: Implement StatusView + template**

```python
from delayu.models_invest import InvestExternalTask, InvestIntegrationEvent
from delayu.services.invest_journal import requeue_dead_letters
from delayu.services.invest_metrics import collect_metrics
from delayu.services.invest_pipeline import run_scheduled_automation


class InvestAutomationStatusView(InvestAutomationAdminMixin, TemplateView):
    template_name = "invest/automation/status.html"
    automation_tab = "status"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        sub = self.get_subsystem()
        channel = self.request.GET.get("channel") or ""
        status = self.request.GET.get("status") or ""
        events = InvestIntegrationEvent.objects.filter(subsystem=sub)
        if channel:
            events = events.filter(channel=channel)
        if status:
            events = events.filter(status=status)
        ctx["metrics"] = collect_metrics(subsystem=sub)
        ctx["events"] = events.select_related("project")[:50]
        ctx["tasks"] = InvestExternalTask.objects.filter(subsystem=sub).exclude(
            status__in=[InvestExternalTask.Status.CANCELLED, InvestExternalTask.Status.AGREED]
        )[:50]
        ctx["filter_channel"] = channel
        ctx["filter_status"] = status
        return ctx

    def post(self, request, *args, **kwargs):
        sub = self.get_subsystem()
        action = request.POST.get("action")
        if action == "run":
            result = run_scheduled_automation(subsystem=sub)
            messages.success(request, f"Прогон выполнен (run #{result.get('metrics_run_id')}).")
        elif action == "requeue_dead":
            n = requeue_dead_letters(subsystem=sub)
            messages.success(request, f"Dead-letter перепоставлено: {n}.")
        else:
            messages.warning(request, "Неизвестное действие.")
        return redirect("invest-automation-status")
```

Template: metric cards (reuse hub-like `card` stats), filter query form, events table, tasks table, two POST buttons with CSRF.

- [ ] **Step 4: Run pass + commit**

Run: `pytest delayu/tests/test_invest_automation_ui.py -k status -v`

```bash
git add delayu/views_invest_automation.py delayu/templates/invest/automation/status.html delayu/tests/test_invest_automation_ui.py
git commit -m "feat(invest): add automation status tab with run/requeue"
```

---

### Task 7: Menu item with role gate

**Files:**
- Modify: `delayu/menu.py`
- Modify: `delayu/tests/test_invest_automation_ui.py`

**Interfaces:**
- Extends menu items with optional `role_codes: list[str]`
- If `role_codes` present: show when `user_can_manage_invest_automation` **or** (legacy) role.code in list — for this item use helper directly when `url_name == "invest-automation"` OR general rule: if `role_codes`, require `membership.role.code in role_codes or is_platform_admin or superuser`

- [ ] **Step 1: Failing tests**

```python
from delayu.menu import build_menu_for_membership


@pytest.mark.django_db
def test_menu_shows_automation_for_admin(invest_roles_ctx):
    user, membership = _member(invest_roles_ctx, "adm10", "invest_admin")
    urls = [i.get("url") for i in build_menu_for_membership(membership) if "url" in i]
    assert "invest-automation" in urls


@pytest.mark.django_db
def test_menu_hides_automation_for_agency(invest_roles_ctx):
    user, membership = _member(invest_roles_ctx, "ag10", "invest_agency")
    urls = [i.get("url") for i in build_menu_for_membership(membership) if "url" in i]
    assert "invest-automation" not in urls
```

- [ ] **Step 2: Run fail**

Expected: FAIL (item missing or visible to agency)

- [ ] **Step 3: Implement**

In invest section items:

```python
{
    "url_name": "invest-automation",
    "codes": ["M22"],
    "icon": "ri-robot-2-line",
    "label": "Автоматизация",
    "role_codes": ["invest_admin"],
},
```

In `build_menu_for_membership` loop, after module code checks:

```python
role_codes = item.get("role_codes")
if role_codes:
    from delayu.services.invest_automation_access import user_can_manage_invest_automation
    # Prefer helper when this is the automation URL; general rule:
    if item["url_name"] == "invest-automation":
        if not user_can_manage_invest_automation(membership.user, membership):
            continue
    elif membership.role.code not in role_codes and not (
        membership.user.is_superuser or is_platform_admin(membership.user)
    ):
        continue
```

Import `is_platform_admin` from `delayu.services.scope` at top of function if needed.

- [ ] **Step 4: Run pass + commit**

```bash
git add delayu/menu.py delayu/tests/test_invest_automation_ui.py
git commit -m "feat(invest): gate automation menu item to admins"
```

---

### Task 8: Integrations hub status card

**Files:**
- Create: `delayu/templates/platform/integrations/_invest_automation_card.html`
- Modify: `delayu/views_integrations.py` (`IntegrationHubView.get_context_data`)
- Modify: `delayu/templates/platform/integrations/hub.html`
- Modify: `delayu/tests/test_invest_automation_ui.py`

**Interfaces:**
- Produces context keys: `invest_automation_card` (`None` or dict with `sandbox`, `inbound`, `outbound`, `errors_24h`, `settings_url`)

- [ ] **Step 1: Failing test**

```python
@pytest.mark.django_db
def test_integrations_hub_shows_invest_card(client, invest_roles_ctx):
    # Need M42 permission for hub
    from delayu.models import RoleModulePermission
    module42 = ModuleCatalog.objects.create(code="M42", name="Integrations")
    SubsystemModule.objects.create(subsystem=invest_roles_ctx["sub"], module=module42, enabled=True)
    RoleModulePermission.objects.create(
        role=invest_roles_ctx["roles"]["invest_admin"],
        module=module42,
        can_view=True,
        can_create=False,
        can_change=False,
        can_delete=False,
    )
    user, _ = _member(invest_roles_ctx, "adm11", "invest_admin")
    ensure_automation_config(invest_roles_ctx["sub"])
    client.force_login(user)
    resp = client.get(reverse("platform-integrations"))
    assert resp.status_code == 200
    assert b"invest-automation" in resp.content or "Автоматизация".encode("utf-8") in resp.content
```

- [ ] **Step 2: Run fail**

Expected: page 200 but assertion fails (no card)

- [ ] **Step 3: Implement context + partial**

In `IntegrationHubView.get_context_data`, after membership:

```python
ctx["invest_automation_card"] = None
if m.subsystem.industry_template == "invest":
    from datetime import timedelta
    from django.utils import timezone
    from delayu.models_invest import InvestIntegrationEvent
    from delayu.services.invest_flags import ensure_automation_config
    cfg = ensure_automation_config(m.subsystem)
    flags = cfg.get_flags()
    since = timezone.now() - timedelta(hours=24)
    errors_24h = InvestIntegrationEvent.objects.filter(
        subsystem=m.subsystem,
        status=InvestIntegrationEvent.Status.ERROR,
        created_at__gte=since,
    ).count()
    ctx["invest_automation_card"] = {
        "sandbox": flags.get("sandbox"),
        "inbound": flags.get("bitrix_inbound"),
        "outbound": flags.get("bitrix_outbound"),
        "smev_mock": flags.get("smev_mock"),
        "errors_24h": errors_24h,
        "settings_url": reverse("invest-automation"),
    }
```

Partial: card with badges + link «Открыть настройки». Include in `hub.html` when `invest_automation_card`.

- [ ] **Step 4: Run pass + commit**

```bash
git add delayu/views_integrations.py delayu/templates/platform/integrations/_invest_automation_card.html delayu/templates/platform/integrations/hub.html delayu/tests/test_invest_automation_ui.py
git commit -m "feat(invest): show automation status card on integrations hub"
```

---

### Task 9: Full suite + manual smoke

**Files:** none new (verification only)

- [ ] **Step 1: Run full UI test module**

Run: `pytest delayu/tests/test_invest_automation_ui.py -v`

Expected: all PASS

- [ ] **Step 2: Run related automation regression**

Run: `pytest delayu/tests/test_invest_automation.py -v --maxfail=5`

Expected: PASS (no regressions)

- [ ] **Step 3: Manual smoke (local)**

1. Login `invest_admin` / `invest_admin` on `http://127.0.0.1:8000/`
2. Menu → Автоматизация → all four tabs
3. Toggle a flag, save; refresh; confirm
4. Open `/integrations/` → see invest card
5. Login `invest_agency` → no menu item; `/invest/automation/` redirects

- [ ] **Step 4: Final commit only if uncommitted doc/test polish remains**

```bash
git status
# commit leftover test/doc fixes if any
```

---

## Spec coverage checklist

| Spec requirement | Task |
| --- | --- |
| Connection tab (URL/token/contract/webhook) | 3 |
| Flags / components tab | 4 |
| Mapping + reset v1 | 2, 5 |
| Status metrics/journal/tasks/run/requeue | 6 |
| `nav nav-pills` separate URLs | 3 |
| Access invest_admin + platform admin | 1, 3, 7 |
| Menu gate | 7 |
| Integrations hub card | 8 |
| No new models | all |
| Tests for admin/agency/run/hub | 1–8 |

## Self-review notes

- No TBD placeholders in steps.
- `InvestAutomationAdminMixin.dispatch` must not double-call invest checks incorrectly — Task 3 embeds explicit membership + access gate.
- Stage mapping always lists `[funnel, stage]` after save/reset.
- Empty mapping save warns and does not wipe (spec).
- Token required only when inbound enabled (connection form uses current instance flags).
