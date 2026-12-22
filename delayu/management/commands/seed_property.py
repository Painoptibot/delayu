"""Развёртывание контура «АИС Имущество»: подсистема, модули, роли, демо-пользователи."""

from datetime import date
from decimal import Decimal

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from delayu.models import (
    ModuleCatalog,
    Organization,
    Role,
    RoleModulePermission,
    Subsystem,
    SubsystemMembership,
    SubsystemModule,
)
from delayu.models_property import (
    PropertyBasisDocument,
    PropertyEncumbrance,
    PropertyLink,
    PropertyObject,
    PropertyPrevRecordCase,
    PropertyRight,
    PropertySubject,
    PropertyValue,
)
from delayu.services.property_objects import change_object, include_object
from delayu.services.property_roles import (
    PROPERTY_MODULE_CODES,
    ROLE_SPECS,
    perm_for_role,
)
from delayu.services.property_templates import ensure_property_templates

User = get_user_model()

SUBSYSTEM_CODE = "property-krd"

ORGANIZATIONS = (
    ("dmsigz", "Департамент муниципальной собственности и городских земель"),
    ("holder-demo", "МБУ «Демонстрационное учреждение» (балансодержатель)"),
    ("tenant-demo", "ООО «Демо-Арендатор» (арендатор)"),
)

DEMO_USERS = (
    ("prop_admin", "Администратор", "Контура", "prop_admin", "dmsigz"),
    ("prop_registry", "Ирина", "Реестрова", "prop_registry", "dmsigz"),
    ("prop_land", "Олег", "Земельный", "prop_land", "dmsigz"),
    ("prop_lease", "Анна", "Арендная", "prop_lease", "dmsigz"),
    ("prop_enterprises", "Павел", "Учрежденский", "prop_enterprises", "dmsigz"),
    ("prop_finance", "Елена", "Расчётная", "prop_finance", "dmsigz"),
    ("prop_privatization", "Сергей", "Приватизационный", "prop_privatization", "dmsigz"),
    ("prop_legal", "Марина", "Юридическая", "prop_legal", "dmsigz"),
    ("prop_uzhv", "Наталья", "Жилищная", "prop_uzhv", "dmsigz"),
    ("prop_viewer", "Виктор", "Наблюдатель", "prop_viewer", "dmsigz"),
    ("prop_holder", "Ольга", "Балансодержатель", "prop_holder", "holder-demo"),
    ("prop_tenant", "Тимур", "Арендаторов", "prop_tenant", "tenant-demo"),
)

# Ключевая ставка Банка России с её введения; последующие значения вносятся в «Справочные параметры» по решениям ЦБ.
KEY_RATE_HISTORY = (
    (date(2013, 9, 13), "5.5"),
    (date(2014, 3, 3), "7"),
    (date(2014, 4, 28), "7.5"),
    (date(2014, 7, 28), "8"),
    (date(2014, 11, 5), "9.5"),
    (date(2014, 12, 12), "10.5"),
    (date(2014, 12, 16), "17"),
    (date(2015, 2, 2), "15"),
    (date(2015, 3, 16), "14"),
    (date(2015, 5, 5), "12.5"),
    (date(2015, 6, 16), "11.5"),
    (date(2015, 8, 3), "11"),
    (date(2016, 6, 14), "10.5"),
    (date(2016, 9, 19), "10"),
    (date(2017, 3, 27), "9.75"),
    (date(2017, 5, 2), "9.25"),
    (date(2017, 6, 19), "9"),
    (date(2017, 9, 18), "8.5"),
    (date(2017, 10, 30), "8.25"),
    (date(2017, 12, 18), "7.75"),
    (date(2018, 2, 12), "7.5"),
    (date(2018, 3, 26), "7.25"),
    (date(2018, 9, 17), "7.5"),
    (date(2018, 12, 17), "7.75"),
    (date(2019, 6, 17), "7.5"),
    (date(2019, 7, 29), "7.25"),
    (date(2019, 9, 9), "7"),
    (date(2019, 10, 28), "6.5"),
    (date(2019, 12, 16), "6.25"),
    (date(2020, 2, 10), "6"),
    (date(2020, 4, 27), "5.5"),
    (date(2020, 6, 22), "4.5"),
    (date(2020, 7, 27), "4.25"),
    (date(2021, 3, 22), "4.5"),
    (date(2021, 4, 26), "5"),
    (date(2021, 6, 15), "5.5"),
    (date(2021, 7, 26), "6.5"),
    (date(2021, 9, 13), "6.75"),
    (date(2021, 10, 25), "7.5"),
    (date(2021, 12, 20), "8.5"),
    (date(2022, 2, 14), "9.5"),
    (date(2022, 2, 28), "20"),
    (date(2022, 4, 11), "17"),
    (date(2022, 5, 4), "14"),
    (date(2022, 5, 27), "11"),
    (date(2022, 6, 14), "9.5"),
    (date(2022, 7, 25), "8"),
    (date(2022, 9, 19), "7.5"),
    (date(2023, 7, 24), "8.5"),
    (date(2023, 8, 15), "12"),
    (date(2023, 9, 18), "13"),
    (date(2023, 10, 30), "15"),
    (date(2023, 12, 18), "16"),
    (date(2024, 7, 29), "18"),
    (date(2024, 9, 16), "19"),
    (date(2024, 10, 28), "21"),
    (date(2025, 6, 9), "20"),
    (date(2025, 7, 28), "18"),
    (date(2025, 9, 15), "17"),
    (date(2025, 10, 27), "16.5"),
)


class Command(BaseCommand):
    help = "Создаёт подсистему «АИС Имущество» (property-krd): модули, роли, права, демо-пользователей"

    def add_arguments(self, parser):
        parser.add_argument("--no-users", action="store_true", help="Не создавать демо-пользователей")
        parser.add_argument("--no-demo-data", action="store_true", help="Не создавать демо-объекты реестра")

    @transaction.atomic
    def handle(self, *args, **options):
        call_command("seed_catalog", verbosity=0)
        subsystem, created = Subsystem.objects.update_or_create(
            code=SUBSYSTEM_CODE,
            defaults={
                "name": "АИС Имущество — ДМСиГЗ Краснодар",
                "description": "Учёт муниципального имущества, договоров, начислений и расчётов",
                "status": Subsystem.Status.ACTIVE,
                "primary_color": "#1F3864",
                "industry_template": "property",
            },
        )
        self.stdout.write(f"{'Создана' if created else 'Обновлена'} подсистема: {subsystem.name}")

        self._enable_modules(subsystem)
        orgs = self._seed_orgs(subsystem)
        roles = self._seed_roles(subsystem)
        if not options["no_users"]:
            self._seed_users(subsystem, orgs, roles)
        for admin in User.objects.filter(is_superuser=True, is_active=True):
            SubsystemMembership.objects.get_or_create(
                user=admin, subsystem=subsystem,
                defaults={"organization": orgs["dmsigz"], "role": roles["prop_admin"], "is_default": False},
            )
        ensure_property_templates(subsystem)
        self._seed_calc(subsystem)
        self._seed_sed(subsystem)
        if not options["no_demo_data"]:
            self._seed_demo_registry(subsystem, orgs)
            self._seed_demo_prev_records(subsystem)
            self._seed_demo_contracts(subsystem)
            self._seed_demo_payments(subsystem)
            self._seed_demo_claims(subsystem)
            self._seed_demo_documents(subsystem)
            self._seed_demo_holder(subsystem)
            self._seed_demo_reports(subsystem)
            self._seed_demo_integrations(subsystem)
            self._seed_demo_decisions(subsystem)
            self._seed_demo_trades(subsystem)
            self._seed_demo_control(subsystem)
            self._seed_demo_appeals(subsystem)
            self._seed_demo_tenant(subsystem)
            self._seed_demo_special(subsystem)
            self._seed_demo_stock(subsystem)
            self._seed_demo_points(subsystem)
            self._seed_demo_contours(subsystem)
            self._seed_demo_ops(subsystem)

        self.stdout.write(self.style.SUCCESS(f"Контур «АИС Имущество» развёрнут (code={SUBSYSTEM_CODE})"))

    def _enable_modules(self, subsystem):
        enabled = set(PROPERTY_MODULE_CODES)
        try:
            entitlement_model = apps.get_model("delayu", "LicenseEntitlement")
        except LookupError:
            entitlement_model = None
        for mod in ModuleCatalog.objects.all():
            SubsystemModule.objects.update_or_create(
                subsystem=subsystem, module=mod, defaults={"enabled": mod.code in enabled}
            )
            if mod.code in enabled and entitlement_model is not None:
                entitlement_model.objects.update_or_create(
                    subsystem=subsystem, module=mod, defaults={"valid_until": None}
                )

    def _seed_orgs(self, subsystem):
        orgs = {}
        for code, name in ORGANIZATIONS:
            orgs[code], _ = Organization.objects.update_or_create(
                subsystem=subsystem, code=code, defaults={"name": name, "is_active": True}
            )
        return orgs

    def _seed_roles(self, subsystem):
        roles = {}
        modules = list(ModuleCatalog.objects.all())
        for code, spec in ROLE_SPECS.items():
            role, _ = Role.objects.update_or_create(
                subsystem=subsystem,
                code=code,
                defaults={
                    "name": spec["label"],
                    "is_system": spec.get("system", False),
                    "is_subsystem_admin": spec.get("subsystem_admin", False),
                },
            )
            for mod in modules:
                RoleModulePermission.objects.update_or_create(
                    role=role, module=mod, defaults=perm_for_role(code, mod.code)
                )
            roles[code] = role
        return roles

    def _seed_users(self, subsystem, orgs, roles):
        for username, first, last, role_code, org_code in DEMO_USERS:
            user, _ = User.objects.update_or_create(
                username=username,
                defaults={"email": f"{username}@property-krd.local", "first_name": first, "last_name": last},
            )
            user.set_password(username)
            user.save(update_fields=["password"])
            SubsystemMembership.objects.update_or_create(
                user=user,
                subsystem=subsystem,
                defaults={"organization": orgs[org_code], "role": roles[role_code], "is_default": True},
            )
            if not user.is_superuser:
                SubsystemMembership.objects.filter(user=user).exclude(subsystem=subsystem).delete()
            self.stdout.write(f"  {username} / {username} — {ROLE_SPECS[role_code]['label']}")

    def _seed_demo_registry(self, subsystem, orgs):
        if PropertyObject.objects.filter(subsystem=subsystem, legacy_id__startswith="demo-").exists():
            return
        S = PropertySubject
        subjects = {}
        for key, kind, form, name, inn, ogrn, holder, org in (
            ("mo", S.Kind.PUBLIC, "", "Муниципальное образование город Краснодар", "2310032246", "1022301606799", False, None),
            ("school", S.Kind.LEGAL, S.LegalForm.MBU, "МБОУ «Демонстрационная школа № 1»", "2310900001", "1022300000011", True, "holder-demo"),
            ("mup", S.Kind.LEGAL, S.LegalForm.MUP, "МУП «Демо-Горсвет»", "2310900002", "1022300000022", True, None),
            ("tenant", S.Kind.LEGAL, S.LegalForm.COMPANY, "ООО «Демо-Арендатор»", "2310900003", "1022300000033", False, None),
            ("jsc", S.Kind.LEGAL, S.LegalForm.COMPANY, "АО «Демо-Транс»", "2310900004", "1022300000044", False, None),
        ):
            subjects[key], _ = S.objects.get_or_create(
                subsystem=subsystem, inn=inn,
                defaults={
                    "kind": kind, "legal_form": form, "name": name, "ogrn": ogrn, "is_balance_holder": holder,
                    "organization": orgs.get(org) if org else None, "legal_address": "г. Краснодар",
                },
            )
        basis = PropertyBasisDocument.objects.create(
            subsystem=subsystem, kind=PropertyBasisDocument.Kind.RESOLUTION, number="1234",
            date=date(2015, 3, 10), issuer="Администрация МО г. Краснодар", title="О включении имущества в реестр",
        )
        K = PropertyObject.Kind

        def add(key, kind, fields, attrs, included, holder=None, treasury=False):
            return include_object(
                subsystem, kind=kind, fields={**fields, "holder": holder, "in_treasury": treasury}, attrs=attrs,
                included_at=included, basis=basis, legacy_id=f"demo-{key}",
            )

        land = add("land", K.LAND, {
            "name": "Земельный участок под школу", "address": "г. Краснодар, ул. Демонстрационная, 1",
            "cadastral_number": "23:43:0000001:101", "area": Decimal(12500), "purpose": "Для размещения школы",
        }, {"category": "settlements", "boundaries_established": True}, date(2015, 3, 10), subjects["school"])
        school = add("school", K.BUILDING, {
            "name": "Здание школы", "address": "г. Краснодар, ул. Демонстрационная, 1",
            "cadastral_number": "23:43:0000001:2001", "area": Decimal("4820.4"), "purpose": "Нежилое",
        }, {"floors": 3, "year_built": 1978, "wall_material": "Кирпич"}, date(2015, 3, 10), subjects["school"])
        premise = add("premise", K.PREMISE, {
            "name": "Нежилое помещение (казна)", "address": "г. Краснодар, ул. Красная, 100, пом. 3",
            "cadastral_number": "23:43:0000002:3003", "area": Decimal("86.7"), "purpose": "Нежилое",
        }, {"floor": "1", "premise_number": "3"}, date(2016, 6, 1), treasury=True)
        add("light", K.STRUCTURE, {
            "name": "Сети наружного освещения", "address": "г. Краснодар, ул. Северная",
            "cadastral_number": "23:43:0000003:4004", "length_m": Decimal(3200), "purpose": "Сооружение электроэнергетики",
        }, {"structure_type": "Линия электропередачи", "year_built": 2010}, date(2017, 1, 20), subjects["mup"])
        add("bus", K.VEHICLE, {"name": "Автобус школьный", "address": "г. Краснодар"},
            {"brand_model": "ПАЗ 32053-70", "vin": "X1M3205XXH0000001", "year_built": 2017}, date(2017, 9, 1), subjects["school"])
        add("shares", K.SHARES, {"name": "Акции АО «Демо-Транс»"},
            {"issuer_name": "АО «Демо-Транс»", "issuer_inn": "2310900004", "share_type": "обыкновенные",
             "share_count": 51000, "nominal": "100"}, date(2018, 4, 2), treasury=True)

        for obj, kind, holder in ((land, PropertyRight.Kind.PERMANENT_USE, "school"),
                                  (school, PropertyRight.Kind.OPERATIVE, "school")):
            PropertyRight.objects.create(object=obj, kind=kind, holder=subjects[holder], date_from=obj.included_at, basis=basis)
        PropertyRight.objects.create(object=premise, kind=PropertyRight.Kind.OWNERSHIP, holder=subjects["mo"], date_from=premise.included_at)
        PropertyEncumbrance.objects.create(
            object=premise, kind=PropertyEncumbrance.Kind.LEASE, beneficiary=subjects["tenant"],
            date_from=date(2024, 1, 1), date_to=date(2028, 12, 31), contract_number="А-17/2024", area=Decimal("86.7"),
        )
        PropertyLink.objects.create(from_object=school, to_object=land, kind=PropertyLink.Kind.LAND_UNDER)
        for obj, amount, residual in ((school, "38450000", "12100000"), (premise, "2140000", "1870000")):
            PropertyValue.objects.create(object=obj, kind=PropertyValue.Kind.BALANCE, amount=Decimal(amount), date=date(2025, 1, 1))
            PropertyValue.objects.create(object=obj, kind=PropertyValue.Kind.RESIDUAL, amount=Decimal(residual), date=date(2025, 1, 1))
        change_object(
            school, fields={"area": Decimal("5104.9")}, attrs={"floors": 4}, effective=date(2022, 9, 1),
            note="Реконструкция с надстройкой этажа",
        )
        self.stdout.write("  Демо-объекты реестра созданы")

    def _seed_calc(self, subsystem):
        """Справочник параметров, демонстрационные методики и правила пени. Существующие записи не меняются."""
        from delayu.models_property_contracts import (
            CalcMethod,
            CalcParameter,
            CalcParameterValue,
            PenaltyRule,
        )

        key_rate, _ = CalcParameter.objects.get_or_create(
            subsystem=subsystem, code="key_rate",
            defaults={"name": "Ключевая ставка Банка России", "unit": "% годовых", "npa": "Решения Совета директоров Банка России"},
        )
        for day, value in KEY_RATE_HISTORY:
            CalcParameterValue.objects.get_or_create(parameter=key_rate, valid_from=day, defaults={"value": Decimal(value)})
        base_rate, created = CalcParameter.objects.get_or_create(
            subsystem=subsystem, code="base_rate",
            defaults={"name": "Базовая ставка арендной платы (демо)", "unit": "руб./кв. м в год"},
        )
        if created:
            CalcParameterValue.objects.create(parameter=base_rate, valid_from=date(2024, 1, 1), value=Decimal(1500))
        CalcMethod.objects.get_or_create(
            subsystem=subsystem, code="rent_area_rate",
            defaults={
                "name": "Аренда нежилых помещений: площадь × ставка × коэффициенты (демо)",
                "formula": "area * base_rate * k_location * k_purpose",
                "contract_params": [{"code": "area", "label": "Площадь, кв. м"},
                                    {"code": "k_location", "label": "Коэффициент местоположения"},
                                    {"code": "k_purpose", "label": "Коэффициент вида деятельности"}],
                "contract_kinds": ["lease_treasury", "lease_holder"],
            },
        )
        CalcMethod.objects.get_or_create(
            subsystem=subsystem, code="land_cadastral_percent",
            defaults={
                "name": "Аренда земельного участка: % от кадастровой стоимости (демо)",
                "formula": "cadastral_value * rate_percent / 100",
                "contract_params": [{"code": "cadastral_value", "label": "Кадастровая стоимость, руб."},
                                    {"code": "rate_percent", "label": "Ставка, % кадастровой стоимости"}],
                "contract_kinds": ["lease_land_mo", "lease_land_undiv", "servitude"],
            },
        )
        PenaltyRule.objects.get_or_create(
            subsystem=subsystem, code="key_rate_300",
            defaults={"name": "1/300 ключевой ставки за день", "kind": PenaltyRule.Kind.KEY_RATE_FRACTION, "value": Decimal(300)},
        )
        PenaltyRule.objects.get_or_create(
            subsystem=subsystem, code="percent_01",
            defaults={"name": "0,1 % за день", "kind": PenaltyRule.Kind.PERCENT_PER_DAY, "value": Decimal("0.1")},
        )

    def _seed_demo_contracts(self, subsystem):
        from django.utils import timezone

        from delayu.models_property_contracts import (
            CalcMethod,
            LeaseContract,
            PenaltyRule,
        )
        from delayu.services import property_contracts as pc
        from delayu.services.property_accrual import accrue, month_end

        if LeaseContract.objects.filter(subsystem=subsystem, legacy_id__startswith="demo-").exists():
            return
        subjects = {s.inn: s for s in PropertySubject.objects.filter(subsystem=subsystem)}
        objects = {o.legacy_id: o for o in PropertyObject.objects.filter(subsystem=subsystem, legacy_id__startswith="demo-")}
        if "demo-premise" not in objects:
            return
        mo, tenant, jsc = subjects["2310032246"], subjects["2310900003"], subjects["2310900004"]
        rule = PenaltyRule.objects.get(subsystem=subsystem, code="key_rate_300")
        K = LeaseContract.Kind
        lease = pc.create_contract(
            subsystem,
            fields={"number": "А-17/2024", "signed_at": date(2023, 12, 20), "kind": K.LEASE_TREASURY, "lessor": mo,
                    "tenant": tenant, "date_from": date(2024, 1, 1), "date_to": date(2028, 12, 31),
                    "purpose": "Офис", "legacy_id": "demo-lease"},
            items=[{"object": objects["demo-premise"], "area": Decimal("86.7")}],
            obligation={"method": CalcMethod.objects.get(subsystem=subsystem, code="rent_area_rate"),
                        "penalty_rule": rule, "due_day": 10, "kbk": "92311105074040000120", "oktmo": "03701000"},
            params={"area": "86.7", "k_location": "1.2", "k_purpose": "1.0"},
        )
        servitude = pc.create_contract(
            subsystem,
            fields={"number": "", "signed_at": date(2025, 2, 20), "kind": K.SERVITUDE, "lessor": mo, "tenant": jsc,
                    "date_from": date(2025, 3, 1), "date_to": date(2030, 2, 28),
                    "purpose": "Прокладка кабельной линии", "legacy_id": "demo-servitude"},
            items=[{"object": objects["demo-land"], "area": Decimal(120)}],
            obligation={"penalty_rule": rule, "periodicity": "quarter", "due_day": 10},
            params={"annual_amount": "24000"},
        )
        until = month_end(timezone.localdate())
        for contract in (lease, servitude):
            pc.activate(contract)
            accrue(contract.obligations.get(), until)
        self.stdout.write("  Демо-договоры созданы")

    def _seed_demo_payments(self, subsystem):
        from datetime import timedelta

        from django.utils import timezone

        from delayu.models_property_contracts import LeaseContract, PropertyAccrual
        from delayu.models_property_payments import Payment
        from delayu.services import property_payments as pay
        from delayu.services.property_penalty import accrue_penalty

        settings = pay.settings_for(subsystem)
        if not settings.payee_name:
            for field, value in {
                "payee_name": "УФК по Краснодарскому краю (ДМСиГЗ администрации МО г. Краснодар) — демо-реквизиты",
                "payee_inn": "2310032246", "payee_kpp": "231001001", "treasury_account": "03100643000000011800",
                "corr_account": "40102810945370000010", "bik": "010349101", "default_oktmo": "03701000",
                "bank_name": "ЮЖНОЕ ГУ БАНКА РОССИИ//УФК по Краснодарскому краю г. Краснодар",
            }.items():
                setattr(settings, field, value)
            settings.save()
        if Payment.objects.filter(subsystem=subsystem).exists():
            return
        contracts = {c.legacy_id: c for c in LeaseContract.objects.filter(subsystem=subsystem, legacy_id__startswith="demo-")
                     .select_related("tenant")}
        if "demo-lease" not in contracts:
            return
        today = timezone.localdate()
        paid_until = (today.replace(day=1) - timedelta(days=1)).replace(day=1) - timedelta(days=1)
        number = 4100
        for legacy_id, late in (("demo-lease", {date(2025, 3, 10): 23}), ("demo-servitude", {})):
            contract = contracts.get(legacy_id)
            if contract is None:
                continue
            ob = contract.obligations.get()
            accruals = ob.accruals.filter(kind=PropertyAccrual.Kind.PRINCIPAL, due_date__lte=paid_until).order_by("due_date")
            for a in accruals:
                number += 1
                day = a.due_date + timedelta(days=late.get(a.due_date, -2))
                payment, _ = pay.create_payment(subsystem, {
                    "date": day, "amount": a.amount, "doc_number": str(number), "doc_date": day,
                    "payer_name": contract.tenant.name, "payer_inn": contract.tenant.inn, "kbk": ob.kbk, "oktmo": ob.oktmo,
                    "purpose": f"Оплата по договору № {contract.number} за период {a.period_from:%m.%Y}",
                })
                pay.auto_allocate(payment)
            if ob.penalty_rule_id and ob.accruals.filter(kind=PropertyAccrual.Kind.PENALTY).exists():
                accrue_penalty(ob, today)
        for doc, inn, name, amount, purpose in (
            ("731", "2310999901", "ООО «Южная торговая компания»", "18500.00", "Арендная плата за октябрь"),
            ("88", "", "Петров Пётр Петрович", "4200.00", "Оплата аренды, без договора"),
        ):
            payment, _ = pay.create_payment(subsystem, {
                "date": today - timedelta(days=5), "amount": amount, "doc_number": doc, "payer_name": name,
                "payer_inn": inn, "kbk": "92311105074040000120", "purpose": purpose,
            })
            pay.auto_allocate(payment)
        self.stdout.write("  Демо-платежи созданы")

    def _seed_demo_claims(self, subsystem):
        """Претензия по аренде с истёкшим сроком и иск в производстве; претензия по сервитуту — проект."""
        from datetime import datetime, timedelta

        from django.utils import timezone

        from delayu.models_property_claims import Claim, CourtHearing, Lawsuit
        from delayu.models_property_contracts import LeaseContract
        from delayu.services import property_claims as pc

        if Claim.objects.filter(subsystem=subsystem).exists():
            return
        user = (User.objects.filter(username="prop_legal").first()
                or User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first())
        contracts = {c.legacy_id: c for c in LeaseContract.objects.filter(subsystem=subsystem, legacy_id__startswith="demo-")
                     .select_related("tenant")}
        if user is None or "demo-lease" not in contracts:
            return
        today = timezone.localdate()
        try:
            claim = pc.create_claim(contracts["demo-lease"], on_date=today - timedelta(days=20),
                                    claim_date=today - timedelta(days=20), due_days=10, user=user)
            pc.mark_sent(claim, sent_at=today - timedelta(days=19), tracking="35000099000011")
            pc.mark_delivered(claim, delivered_at=today - timedelta(days=15))
            pc.check_claim(claim, today)
            suit = pc.create_lawsuit(contracts["demo-lease"], on_date=today, claim=claim, lawyer=user, user=user)
            pc.file_lawsuit(suit, filed_at=today - timedelta(days=2))
            pc.accept_lawsuit(suit, accepted_at=today, case_number="А32-00000/2026-ДЕМО")
            pc.add_hearing(suit, starts_at=timezone.make_aware(datetime.combine(today + timedelta(days=12), datetime.min.time())
                                                               + timedelta(hours=10, minutes=30)),
                           instance=CourtHearing.Instance.FIRST, kind="Предварительное заседание", room="305",
                           judge="Судья (демо)", user=user)
            if "demo-servitude" in contracts:
                pc.create_claim(contracts["demo-servitude"], on_date=today, user=user)
        except pc.ClaimError as exc:
            self.stdout.write(f"  Демо-претензии не созданы: {exc}")
            return
        self.stdout.write(f"  Демо-претензии и иск созданы ({Lawsuit.objects.filter(subsystem=subsystem).count()} иск)")

    def _seed_sed(self, subsystem):
        """Коннектор СЭД (эмулятор) и типовой маршрут согласования исходящих писем."""
        from delayu.models import BPMTemplate
        from delayu.services import property_sed as sed
        from delayu.services.property_docs import ROUTE_PREFIX

        ep = sed.get_endpoint(subsystem)
        admin = User.objects.filter(username="prop_admin").first()
        if admin and not ep.config.get("service_user"):
            ep.config["service_user"] = admin.pk
            ep.save(update_fields=["config"])
        legal = User.objects.filter(username="prop_legal").first()
        if admin and legal:
            BPMTemplate.objects.get_or_create(
                subsystem=subsystem, code=f"{ROUTE_PREFIX}-letters",
                defaults={"name": "Исходящие письма: юрист → начальник", "description": "Маршрут согласования документов контура",
                          "steps": [{"id": "s1", "name": "Правовая экспертиза", "assignee_id": legal.pk},
                                    {"id": "s2", "name": "Подписание", "assignee_id": admin.pk}]},
            )

    def _seed_demo_documents(self, subsystem):
        """Исходящее письмо, зарегистрированное в эмуляторе СЭД, и входящее заявление на исполнении."""
        from io import BytesIO

        from docx import Document

        from delayu.models import PropertyDocument
        from delayu.models_property_contracts import LeaseContract
        from delayu.services import property_docs as pd
        from delayu.services import property_sed as sed

        legal = User.objects.filter(username="prop_legal").first()
        if legal is not None:
            pd.backfill(subsystem, legal)
        if PropertyDocument.objects.filter(subsystem=subsystem, title__startswith="Уведомление об изменении реквизитов").exists():
            return
        author = User.objects.filter(username="prop_lease").first()
        contract = LeaseContract.objects.filter(subsystem=subsystem, legacy_id="demo-lease").first()
        if author is None or contract is None:
            return
        buf = BytesIO()
        d = Document()
        d.add_paragraph("Уведомление об изменении реквизитов для перечисления арендной платы (демонстрационный документ).")
        d.save(buf)
        try:
            doc = pd.create_document(subsystem, author, direction=PropertyDocument.Direction.OUT,
                                     category=PropertyDocument.Category.NOTICE, contract=contract,
                                     title=f"Уведомление об изменении реквизитов по договору {contract.number}",
                                     file_name="uvedomlenie.docx", content=buf.getvalue())
            pd.register(doc, author)
            sed.queue_document(doc, author)
            ep = sed.get_endpoint(subsystem)
            ep.config["default_assignee"] = author.pk
            ep.save(update_fields=["config"])
            sed.demo_incoming(subsystem, contract=contract)
            sed.exchange(subsystem)
            ep.config["default_assignee"] = None
            ep.save(update_fields=["config"])
        except (pd.DocError, sed.SedError, OSError) as exc:
            self.stdout.write(f"  Демо-документы не созданы: {exc}")
            return
        self.stdout.write(f"  Демо-документы созданы ({PropertyDocument.objects.filter(subsystem=subsystem).count()})")

    def _seed_demo_holder(self, subsystem):
        """Заявки балансодержателя: принятая (госномер автобуса), на рассмотрении — стоимость здания и новый объект."""
        from delayu.models import HolderRequest
        from delayu.services import property_holder as ph

        if HolderRequest.objects.filter(subsystem=subsystem).exists():
            return
        holder_user = User.objects.filter(username="prop_holder").first()
        reviewer = User.objects.filter(username="prop_enterprises").first()
        school = PropertySubject.objects.filter(subsystem=subsystem, inn="2310900001").first()
        bus = PropertyObject.objects.filter(subsystem=subsystem, legacy_id="demo-bus").first()
        building = PropertyObject.objects.filter(subsystem=subsystem, legacy_id="demo-school").first()
        if not (holder_user and reviewer and school and bus and building):
            return
        K = HolderRequest.Kind
        try:
            plate = ph.submit(subsystem, holder_user, school, K.CHANGE, obj=bus, changes={"attrs.reg_plate": "А123ВС123"},
                              effective=date(2026, 10, 1),
                              basis={"kind": "order", "number": "45-ОД", "date": date(2026, 9, 28),
                                     "title": "Приказ о постановке автобуса на учёт в ГИБДД"},
                              comment="Автобус зарегистрирован в ГИБДД, присвоен государственный номер.")
            ph.accept(plate, reviewer, "Сведения сверены со свидетельством о регистрации ТС.")
            ph.submit(subsystem, holder_user, school, K.VALUE,
                      value_rows=[{"object": building, "kind": "balance", "amount": "39120000"},
                                  {"object": building, "kind": "residual", "amount": "11870000", "depreciation": "27250000"}],
                      effective=date(2026, 1, 1),
                      basis={"kind": "other", "number": "12", "date": date(2026, 1, 20),
                             "title": "Бухгалтерская справка о стоимости основных средств"})
            ph.submit(subsystem, holder_user, school, K.NEW, object_kind="movable",
                      changes={"name": "Комплекс интерактивный для кабинета физики", "address": "г. Краснодар, ул. Демонстрационная, 1",
                               "attrs.inventory_number": "101340012", "attrs.year_built": 2026},
                      effective=date(2026, 10, 15),
                      basis={"kind": "act", "number": "17", "date": date(2026, 10, 15),
                             "title": "Акт о приёме-передаче объектов основных средств (ОС-1)"})
        except ph.HolderError as exc:
            self.stdout.write(f"  Демо-заявки балансодержателя не созданы: {exc}")
            return
        self.stdout.write("  Демо-заявки балансодержателя созданы")

    def _seed_demo_reports(self, subsystem):
        """Сохранённая выборка, регламентный отчёт и ошибочный платёж с заявкой на возврат."""
        from datetime import timedelta

        from django.utils import timezone

        from delayu.models import Payment, PropertyQuery, PropertyReportSubscription
        from delayu.services import property_payments as pay
        from delayu.services.property_report_schedule import next_run

        finance = User.objects.filter(username="prop_finance").first()
        if finance is None or PropertyQuery.objects.filter(subsystem=subsystem).exists():
            return
        org = SubsystemMembership.objects.filter(user=finance, subsystem=subsystem).values_list("organization_id", flat=True).first()
        PropertyQuery.objects.create(
            subsystem=subsystem, name="Договоры по видам и статусам", entity="contracts", owner=finance,
            organization_id=org, shared=True,
            spec={"fields": [], "filters": [{"field": "status", "op": "ne", "value": "draft"}], "group": "kind",
                  "sums": [], "order": "", "limit": 1000},
        )
        sub = PropertyReportSubscription.objects.create(
            subsystem=subsystem, name="Задолженность по договорам на конец прошлого месяца", report_code="debts",
            params={"group": "", "on_date": "prev_month_end"}, fmt="xlsx", frequency="monthly", month_day=1, run_hour=7,
            owner=finance,
        )
        sub.recipients.add(finance)
        sub.next_run_at = next_run(sub)
        sub.save(update_fields=["next_run_at"])
        if not Payment.objects.filter(subsystem=subsystem, doc_number="905").exists():
            day = timezone.localdate() - timedelta(days=3)
            payment, _ = pay.create_payment(subsystem, {
                "date": day, "amount": "1500.00", "doc_number": "905", "doc_date": day, "payer_name": "Сидорова Анна Викторовна",
                "payer_inn": "231099990077", "kbk": "92311105074040000120",
                "purpose": "Оплата аренды (платёж направлен ошибочно)",
            })
            pay.create_refund(payment, amount=Decimal("1500.00"), reason="Ошибочное перечисление, заявление плательщика от "
                              f"{day:%d.%m.%Y}", recipient="Сидорова Анна Викторовна, счёт 40817810000000000001, "
                              "БИК 040349602 (демо-реквизиты)")
        self.stdout.write("  Демо-выборка, регламентный отчёт и заявка на возврат созданы")

    def _seed_demo_integrations(self, subsystem):
        """Эмулятор СМЭВ с демо-УРН, демо-выгрузка ГАР, почта арендатора и запрос выписки ЕГРН по помещению."""
        from delayu.models import GarObject, PropertyExchange
        from delayu.services import property_egrn, property_gar, property_smev

        cfg = property_smev.settings_for(subsystem)
        if PropertyExchange.objects.filter(subsystem=subsystem).exists():
            return
        cfg.urn, cfg.gisgmp_kbk = cfg.urn or "0A1B2C", cfg.gisgmp_kbk or "92311105074040000120"
        cfg.save()
        if not GarObject.objects.filter(region=cfg.gar_region).exists():
            property_gar.import_archive(property_gar.demo_archive(cfg.gar_region), file_name="Демонстрационная выгрузка ГАР",
                                        region=cfg.gar_region)
        PropertySubject.objects.filter(subsystem=subsystem, inn="2310900003", email="").update(email="arenda@demo.example")
        premise = PropertyObject.objects.filter(subsystem=subsystem, legacy_id="demo-premise").first()
        if premise is not None:
            property_egrn.request_extract(premise, author=User.objects.filter(username="prop_registry").first())
        self.stdout.write("  Демо-интеграции: эмулятор СМЭВ, ГАР, запрос ЕГРН")

    def _seed_demo_decisions(self, subsystem):
        from delayu.models_property_casework import PropertyDecision
        from delayu.services import property_decisions as dec

        if PropertyDecision.objects.filter(subsystem=subsystem).exists():
            return
        objects = {o.legacy_id: o for o in PropertyObject.objects.filter(subsystem=subsystem, legacy_id__startswith="demo-")}
        if "demo-premise" not in objects:
            return
        author = User.objects.filter(username="prop_registry").first()
        K = PropertyDecision.Kind
        smp = dec.create(subsystem, user=author, kind=K.SMP_INCLUDE, title="О включении имущества в перечень для поддержки МСП",
                         due_date=date(2026, 9, 30))
        dec.add_item(smp, obj=objects["demo-premise"])
        dec.submit(smp, user=author)
        dec.sign(smp, act_number="1452-р", act_date=date(2026, 9, 25), user=author)
        dec.execute(smp, day=date(2026, 10, 1), user=author)

        school = PropertySubject.objects.get(subsystem=subsystem, inn="2310900001")
        withdraw = dec.create(subsystem, user=author, kind=K.WITHDRAW, applicant=school, application_date=date(2026, 10, 15),
                              title="Об изъятии излишнего имущества из оперативного управления МБОУ «Демонстрационная школа № 1»",
                              due_date=date(2026, 11, 14), notes="заявление учреждения об отказе от неиспользуемого имущества")
        dec.add_item(withdraw, obj=objects["demo-bus"])
        dec.submit(withdraw, user=author)
        dec.sign(withdraw, act_number="1610-р", act_date=date(2026, 11, 2), user=author)

        scheme = dec.create(subsystem, user=author, kind=K.LAND_SCHEME, act_kind=PropertyDecision.ActKind.RESOLUTION,
                            title="Об утверждении схемы расположения земельного участка на кадастровом плане территории",
                            due_date=date(2026, 12, 1))
        dec.add_item(scheme, description="Земельный участок под размещение сквера, ул. Демонстрационная",
                     cadastral_number="23:43:0000001", area=Decimal(2400))
        self.stdout.write("  Демо-решения: исполненное (перечень МСП), подписанное (изъятие), проект (схема ЗУ)")

    def _seed_demo_trades(self, subsystem):
        from delayu.models_property_trades import (
            Auction,
            PrivatizationItem,
            PrivatizationPlan,
        )
        from delayu.services import property_trades as tr

        if PrivatizationPlan.objects.filter(subsystem=subsystem).exists():
            return
        if not PropertyObject.objects.filter(subsystem=subsystem, legacy_id="demo-premise").exists():
            return
        author = User.objects.filter(username="prop_privatization").first()
        K = PropertyObject.Kind
        basis = PropertyBasisDocument.objects.filter(subsystem=subsystem, number="1234").first()

        def treasury(key, kind, name, address, cadastral, area):
            return include_object(subsystem, kind=kind, fields={"name": name, "address": address, "cadastral_number": cadastral,
                                                                "area": Decimal(area), "purpose": "Нежилое", "in_treasury": True},
                                  attrs={}, included_at=date(2016, 6, 1), basis=basis, legacy_id=f"demo-{key}")

        boiler = treasury("boiler", K.BUILDING, "Здание бывшей котельной", "г. Краснодар, ул. Заводская, 7",
                          "23:43:0000004:5005", "312.5")
        shop = treasury("shop", K.PREMISE, "Нежилое помещение (магазин)", "г. Краснодар, ул. Северная, 12, пом. 1",
                        "23:43:0000005:6006", "64.3")
        office = treasury("office", K.PREMISE, "Нежилое помещение (офис)", "г. Краснодар, ул. Ставропольская, 45, пом. 2",
                          "23:43:0000006:7007", "48.9")
        subjects = {s.inn: s for s in PropertySubject.objects.filter(subsystem=subsystem)}
        tenant, jsc = subjects["2310900003"], subjects["2310900004"]

        plan = tr.create_plan(subsystem, user=author, year_from=2027, year_to=2029, expected_income=Decimal(9800000),
                              title="Прогнозный план (программа) приватизации муниципального имущества на 2027–2029 годы")
        tr.add_plan_item(plan, obj=boiler, method=PrivatizationItem.Method.AUCTION, year=2027, quarter=1,
                         expected_price=Decimal(6500000))
        preemptive = tr.add_plan_item(plan, obj=shop, method=PrivatizationItem.Method.PREEMPTIVE, year=2027, quarter=1,
                                      expected_price=Decimal(3300000), buyer=tenant)
        tr.approve_plan(plan, number="45 п. 3", day=date(2026, 11, 5), user=author)
        tr.send_offer(preemptive, day=date(2026, 11, 10), price=Decimal(3420000), installment_years=5, user=author)

        sale = tr.create_auction(subsystem, user=author, purpose=Auction.Purpose.SALE, form=Auction.Form.AUCTION,
                                 title="Продажа здания бывшей котельной, ул. Заводская, 7")
        tr.add_lot(sale, obj=boiler, start_price=Decimal(6500000))
        lease = tr.create_auction(subsystem, user=User.objects.filter(username="prop_lease").first(),
                                  purpose=Auction.Purpose.LEASE, form=Auction.Form.AUCTION,
                                  title="Право аренды нежилого помещения, ул. Ставропольская, 45, пом. 2")
        tr.add_lot(lease, obj=office, start_price=Decimal(352080), lease_years=5, area=Decimal("48.9"))
        tr.publish(lease, publish_date=date(2026, 11, 2), applications_from=date(2026, 11, 3),
                   applications_to=date(2026, 11, 28), auction_date=date(2026, 12, 3), user=author)
        lot = lease.lots.get()
        tr.register_application(lot, applicant=jsc, day=date(2026, 11, 6), deposit_paid_at=date(2026, 11, 6))
        tr.register_application(lot, applicant=tenant, day=date(2026, 11, 10))
        self.stdout.write("  Демо-приватизация: план 2027–2029, предложение арендатору, торги на продажу и аренду")

    def _seed_demo_control(self, subsystem):
        from delayu.models_property_contracts import LeaseContract
        from delayu.models_property_control import ControlEvent, ControlViolation
        from delayu.services import property_control as ctl

        if ControlEvent.objects.filter(subsystem=subsystem).exists():
            return
        objects = {o.legacy_id: o for o in PropertyObject.objects.filter(subsystem=subsystem, legacy_id__startswith="demo-")}
        if "demo-school" not in objects:
            return
        land_user = User.objects.filter(username="prop_land").first()
        subjects = {s.inn: s for s in PropertySubject.objects.filter(subsystem=subsystem)}
        E = ControlEvent
        check = ctl.create_event(subsystem, user=land_user, scope=E.Scope.PROPERTY, kind=E.Kind.USE_CHECK, planned=True,
                                 basis="План проверок использования имущества на 2026 год", object=objects["demo-school"],
                                 subject=subjects["2310900001"], date_from=date(2026, 10, 12), date_to=date(2026, 10, 16),
                                 assignee=land_user)
        ctl.start(check, day=date(2026, 10, 12), user=land_user)
        ctl.record_act(check, number="ПИ-14", day=date(2026, 10, 16), user=land_user,
                       findings="Здание используется по назначению, сдача в аренду третьим лицам не выявлена.")
        raid = ctl.create_event(subsystem, user=land_user, scope=E.Scope.LAND, kind=E.Kind.INSPECTION,
                                basis="Задание на выездное обследование № 112 по обращению граждан",
                                cadastral_number="23:43:0000007:88", address="г. Краснодар, ул. Заводская, 9",
                                subject=subjects["2310900004"], date_from=date(2026, 10, 20), date_to=date(2026, 10, 20),
                                assignee=land_user)
        ctl.start(raid, day=date(2026, 10, 20), user=land_user)
        violation = ctl.add_violation(raid, kind=ControlViolation.Kind.UNAUTHORIZED, area=Decimal(140),
                                      description="Размещение ограждения и площадки складирования за границами участка")
        ctl.record_act(raid, number="ВО-112", day=date(2026, 10, 20), user=land_user,
                       findings="Фактическое использование превышает площадь по ЕГРН на 140 кв. м.")
        ctl.prescribe(violation, number="ЗК-57", day=date(2026, 10, 21), deadline=date(2027, 1, 21), user=land_user)
        lease = LeaseContract.objects.filter(subsystem=subsystem, number="А-17/2024").first()
        ctl.create_event(subsystem, user=land_user, scope=E.Scope.PROPERTY, kind=E.Kind.USE_CHECK, planned=True,
                         basis="План проверок использования имущества на 2026 год", object=objects["demo-premise"],
                         subject=subjects["2310900003"], contract=lease, date_from=date(2026, 12, 7), date_to=date(2026, 12, 11),
                         assignee=land_user)
        self.stdout.write("  Демо-контроль: проверка без нарушений, обследование с предписанием, плановая проверка")

    def _seed_demo_appeals(self, subsystem):
        from delayu.models_property_requests import PropertyAppeal
        from delayu.services import property_appeals as ap

        if PropertyAppeal.objects.filter(subsystem=subsystem).exists():
            return
        premise = PropertyObject.objects.filter(subsystem=subsystem, legacy_id="demo-premise").first()
        if premise is None:
            return
        registry_user = User.objects.filter(username="prop_registry").first()
        land_user = User.objects.filter(username="prop_land").first()
        subjects = {s.inn: s for s in PropertySubject.objects.filter(subsystem=subsystem)}
        A = PropertyAppeal
        extract = ap.register(subsystem, user=registry_user, kind=A.Kind.EXTRACT, channel=A.Channel.EMAIL,
                              applicant=subjects["2310900003"], object=premise, received_at=date(2026, 10, 28),
                              summary="Прошу выдать выписку из реестра муниципального имущества на арендуемое помещение "
                                      "для представления в банк.")
        ap.take(extract, user=registry_user)
        ap.answer(extract, text="Направляем выписку из реестра муниципального имущества.", day=date(2026, 11, 5),
                  user=registry_user, with_extract=True)
        scheme = ap.register(subsystem, user=land_user, kind=A.Kind.SCHEME, channel=A.Channel.EPGU,
                             epgu_number="20261103002000017", applicant_name="Петров Пётр Петрович",
                             applicant_contact="г. Краснодар, ул. Садовая, 3; +7 900 000-00-03",
                             cadastral_number="23:43:0000008", received_at=date(2026, 11, 3),
                             summary="Утвердить схему расположения земельного участка площадью 1 200 кв. м для ИЖС, "
                                     "образуемого из земель неразграниченной собственности.")
        ap.take(scheme, user=land_user)
        ap.register(subsystem, user=land_user, kind=A.Kind.AGRI_NOTICE, channel=A.Channel.PAPER,
                    applicant_name="Сидорова Анна Викторовна", applicant_contact="Динской район, ст. Южная, ул. Лесная, 8",
                    cadastral_number="23:07:0000000:910", received_at=date(2026, 10, 2),
                    summary="Извещение о намерении продать земельный участок сельскохозяйственного назначения "
                            "площадью 52 000 кв. м по цене 1 800 000 руб. (ст. 8 101-ФЗ).")
        ap.register(subsystem, user=registry_user, kind=A.Kind.TENANT, channel=A.Channel.PAPER,
                    applicant=subjects["2310900004"], received_at=date(2026, 11, 10),
                    summary="Просим разъяснить порядок расчёта пени по договору аренды за III квартал.")
        self.stdout.write("  Демо-обращения: выписка выдана, схема ЗУ с ЕПГУ, извещение 101-ФЗ (просрочено), обращение арендатора")

    def _seed_demo_tenant(self, subsystem):
        from delayu.models_property_contracts import LeaseContract
        from delayu.models_property_requests import TenantAccess
        from delayu.services import property_tenant as pt_

        user = User.objects.filter(username="prop_tenant").first()
        contract = LeaseContract.objects.filter(subsystem=subsystem, number="А-17/2024").select_related("tenant").first()
        if user is None or contract is None or TenantAccess.objects.filter(user=user).exists():
            return
        access = pt_.request_access(subsystem, user, inn=contract.tenant.inn, contract_number=contract.number, via_esia=True)
        pt_.approve(access, user=User.objects.filter(username="prop_lease").first())
        pt_.ask(subsystem, user, subject=contract.tenant, contract=contract,
                summary="Прошу направить акт сверки взаимных расчётов за 2026 год и подтвердить отсутствие задолженности.")
        self.stdout.write("  Демо-кабинет арендатора: prop_tenant привязан к ООО «Демо-Арендатор», обращение из кабинета")

    def _seed_demo_points(self, subsystem):
        """Демо-адреса вымышленные — геокодер их не найдёт, точки задаются вручную."""
        from delayu.models_property import PropertyObjectPoint

        points = {"land": ("45.035600", "38.975300"), "school": ("45.035700", "38.975600"),
                  "premise": ("45.040500", "38.977000"), "boiler": ("45.056000", "38.960000"),
                  "shop": ("45.064500", "38.995000"), "office": ("45.030000", "38.985000")}
        for key, (lat, lng) in points.items():
            obj = PropertyObject.objects.filter(subsystem=subsystem, legacy_id=f"demo-{key}").first()
            if obj and not PropertyObjectPoint.objects.filter(object=obj).exists():
                PropertyObjectPoint.objects.create(object=obj, lat=Decimal(lat), lng=Decimal(lng),
                                                   source=PropertyObjectPoint.Source.IMPORT)

    def _seed_demo_contours(self, subsystem):
        """Демо-контуры (вымышленные границы): здания внутри участка, смежный участок с наложением, точка вне контура."""
        import math

        from delayu.models_property import PropertyObjectContour as C
        from delayu.models_property import PropertyObjectPoint
        from delayu.services import property_geo

        def rect(lat, lng, width, height):
            dlat = height / 2 / 111320
            dlng = width / 2 / (111320 * math.cos(math.radians(lat)))
            ring = [[lng - dlng, lat - dlat], [lng + dlng, lat - dlat], [lng + dlng, lat + dlat],
                    [lng - dlng, lat + dlat], [lng - dlng, lat - dlat]]
            return {"type": "Polygon", "coordinates": [ring]}

        def obj(key):
            return PropertyObject.objects.filter(subsystem=subsystem, legacy_id=f"demo-{key}").first()

        basis = PropertyBasisDocument.objects.filter(subsystem=subsystem, number="1234").first()
        if obj("land") and not obj("land2"):
            include_object(
                subsystem, kind=PropertyObject.Kind.LAND,
                fields={"name": "Земельный участок под торговый павильон (смежный)",
                        "address": "г. Краснодар, ул. Демонстрационная, 1а", "cadastral_number": "23:43:0000001:102",
                        "area": Decimal(6000), "purpose": "Для размещения торгового павильона", "in_treasury": True},
                attrs={"category": "settlements", "boundaries_established": False},
                included_at=date(2018, 5, 14), basis=basis, legacy_id="demo-land2",
            )
        def anchor(key, default):
            target = obj(key)
            point = getattr(target, "point", None) if target else None
            return (float(point.lat), float(point.lng)) if point else default

        # Контуры привязаны к уже стоящим точкам демо-объектов (точки могли быть уточнены на стенде).
        land_lat, land_lng = anchor("land", (45.0356, 38.9753))
        land_c = (land_lat + 0.0002, land_lng - 0.00015)
        school_c = (land_c[0] - 0.0001, land_c[1] + 0.00015)
        land2_c = (land_c[0], land_c[1] + 0.0012)
        boiler_lat, boiler_lng = anchor("boiler", (45.056, 38.96))
        S = C.Source
        trace = {"type": "LineString", "coordinates": [
            [land2_c[1] - 0.02, land2_c[0]], [land2_c[1] + 0.02, land2_c[0]],
            [land2_c[1] + 0.02, land2_c[0] + 39 / 111320]]}
        plan = (
            ("land", rect(*land_c, 130, 110), S.IMPORT),
            ("land2", rect(*land2_c, 100, 60), S.IMPORT),
            ("school", rect(*school_c, 70, 30), S.INSPECTION),
            ("premise", rect(*anchor("premise", (45.0405, 38.977)), 12, 7.2), S.IMPORT),
            ("boiler", rect(boiler_lat + 0.0006, boiler_lng + 0.0008, 20, 14), S.DRAWN),  # точка вне контура — для демонстрации
            ("shop", rect(*anchor("shop", (45.0645, 38.995)), 8, 8), S.IMPORT),
            ("office", rect(*anchor("office", (45.03, 38.985)), 7, 7), S.IMPORT),
            ("light", trace, S.IMPORT),  # трасса сетей освещения длиной около 3,2 км
        )
        for key, geometry, source in plan:
            target = obj(key)
            if target is None or C.objects.filter(object=target).exists():
                continue
            contour = property_geo.save_contour(target, geometry, source=source)
            if key in ("school", "land2"):
                PropertyObjectPoint.objects.filter(object=target, source=PropertyObjectPoint.Source.IMPORT).update(
                    lat=Decimal(str(round(contour.center_lat, 6))), lng=Decimal(str(round(contour.center_lng, 6))))

        from delayu.models_property import PropertyGeoZone as Z

        if not Z.objects.filter(subsystem=subsystem).exists():
            boiler_c = (boiler_lat + 0.0006, boiler_lng + 0.0008)
            for name, kind, basis, geometry in (
                ("Охранная зона газопровода высокого давления (демо)", Z.Kind.PROTECTED,
                 "Постановление Правительства РФ от 20.11.2000 № 878", rect(*land2_c, 20, 150)),
                ("Зона затопления 1 % обеспеченности (демо)", Z.Kind.FLOOD,
                 "Решение Росводресурсов, демонстрационные границы", rect(*boiler_c, 160, 160)),
            ):
                property_geo.save_zone(subsystem, name=name, kind=kind, raw=geometry, basis=basis)
        self.stdout.write("  Демо-контуры и зоны: участки, здания, трасса сетей; наложение, точка вне контура, попадание в зоны")
    def _seed_demo_special(self, subsystem):
        from delayu.models_property_special import LargeFamily, SpecialCase
        from delayu.services import property_families as pf
        from delayu.services import property_special as ps

        if SpecialCase.objects.filter(subsystem=subsystem).exists():
            return
        registry_user = User.objects.filter(username="prop_registry").first()
        land_user = User.objects.filter(username="prop_land").first()
        K, OK = SpecialCase.Kind, SpecialCase.ObjectKind
        ownerless = ps.open_case(subsystem, user=registry_user, kind=K.OWNERLESS, object_kind=OK.STRUCTURE,
                                 name="Сети наружного освещения", address="г. Краснодар, пос. Демонстрационный, ул. Новая",
                                 cadastral_number="23:43:0000011:310", identified_at=date(2025, 6, 2),
                                 source="Обращение ТОС пос. Демонстрационный")
        ps.account(ownerless, day=date(2025, 9, 1), number="23:43:0000011:310-23/050/2025-1", user=registry_user)
        heir, _ = PropertySubject.objects.get_or_create(
            subsystem=subsystem, inn="231000000027",
            defaults={"kind": PropertySubject.Kind.PERSON, "name": "Наследодателев Пётр Ильич",
                      "postal_address": "г. Краснодар, ул. Тихая, 4, кв. 9"},
        )
        escheat = ps.open_case(subsystem, user=registry_user, kind=K.ESCHEAT, object_kind=OK.PREMISE, owner=heir,
                               name="Квартира", address="г. Краснодар, ул. Тихая, 4, кв. 9", area=Decimal("38.6"),
                               cadastral_number="23:43:0000012:1209", identified_at=date(2026, 3, 16),
                               death_date=date(2025, 12, 20), source="Сообщение управляющей компании")
        ps.open_inheritance(escheat, notary="Нотариус Краснодарского нотариального округа Демонстрационная Н. Н.",
                            inheritance_case="12/2026", day=date(2026, 4, 2), user=registry_user)
        ps.open_case(subsystem, user=registry_user, kind=K.MOVABLE, object_kind=OK.VEHICLE,
                     name="Брошенный автомобиль ВАЗ-2107 без г/н", address="г. Краснодар, ул. Заводская, у д. 12",
                     identified_at=date(2026, 10, 20), source="Акт осмотра администрации округа")
        P = LargeFamily.Purpose
        for snils, name, children, purpose, applied in (
            ("112-233-445 95", "Многодетнова Ольга Сергеевна", 3, P.IZHS, date(2019, 4, 11)),
            ("123-456-789 64", "Кубанский Андрей Павлович", 4, P.IZHS, date(2020, 2, 3)),
            ("087-654-303 00", "Садовая Марина Юрьевна", 3, P.GARDEN, date(2022, 9, 14)),
            ("156-789-123 47", "Станичный Иван Николаевич", 5, P.LPH, date(2024, 5, 27)),
        ):
            pf.register(subsystem, user=land_user, applicant=name, snils=snils, children=children, purpose=purpose,
                        applied_at=applied, address="г. Краснодар", decision_number=f"{applied:%Y}/МС-{children}")
        from delayu.services import property_taxlist as tl

        cadastral = list(PropertyObject.objects.filter(subsystem=subsystem, status=PropertyObject.Status.ACTIVE)
                         .exclude(cadastral_number="").exclude(kind=PropertyObject.Kind.LAND)
                         .values_list("cadastral_number", "address")[:2])
        rows = [*cadastral, ("23:43:0201001:1450", "г. Краснодар, ул. Северная, 324"),
                ("23:43:0302015:77", "г. Краснодар, ул. Уральская, 75/1")]
        content = "№;Кадастровый номер;Адрес\n" + "".join(f"{i};{cad};{addr}\n" for i, (cad, addr) in enumerate(rows, 1))
        tl.load(subsystem, year=2026, act="Приказ ДИО КК от 27.12.2025 (демо)", content=content.encode("utf-8"),
                filename="perechen_2026.csv", user=registry_user)
        self.stdout.write("  Демо-особый учёт: бесхозяйное (пора в суд), выморочное (наследственное дело), брошенное ТС; "
                          "очередь многодетных из 4 семей; перечень 378.2 НК на 2026 год")

    def _seed_demo_stock(self, subsystem):
        from delayu.models_property_stock import PropertyWarehouse
        from delayu.services import property_stock as stock

        if PropertyWarehouse.objects.filter(subsystem=subsystem).exists():
            return
        school = PropertySubject.objects.filter(subsystem=subsystem, inn="2310900001").first()
        user = User.objects.filter(username="prop_finance").first()
        treasury = stock.open_warehouse(
            subsystem, code="KAZNA", name="Центральный склад казны", kind="treasury",
            address="г. Краснодар, ул. Северная, 324",
        )
        school_wh = stock.open_warehouse(
            subsystem, code="SCHOOL", name="Склад МБОУ «Демонстрационная школа № 1»", kind="holder",
            address="г. Краснодар, пос. Демонстрационный, ул. Школьная, 1", holder=school,
        )
        paper = stock.open_item(subsystem, code="PAPER", name="Бумага офисная А4", unit="пачка", category="material")
        chair = stock.open_item(subsystem, code="CHAIR", name="Стул офисный", unit="шт", category="movable")
        receipt = stock.draft(
            subsystem, kind="receipt", day=date(2026, 11, 2), warehouse=school_wh,
            basis="Накладная поставщика № 118", user=user,
        )
        stock.add_line(receipt, paper, qty=Decimal("20"), price=Decimal("350"))
        stock.add_line(receipt, chair, qty=Decimal("12"), price=Decimal("4200"))
        stock.post(receipt, user=user)
        move = stock.draft(
            subsystem, kind="transfer", day=date(2026, 11, 18), warehouse=school_wh, warehouse_to=treasury,
            basis="Требование-накладная № 7", user=user,
        )
        stock.add_line(move, paper, qty=Decimal("5"), price=Decimal("350"))
        stock.post(move, user=user)
        self.stdout.write("  Демо-склад: казна и школа, бумага и стулья, поступление и перемещение")

    def _seed_demo_prev_records(self, subsystem):
        from delayu.services import property_prev_records as prev

        if PropertyPrevRecordCase.objects.filter(subsystem=subsystem).exists():
            return
        citizen, _ = PropertySubject.objects.get_or_create(
            subsystem=subsystem, inn="231000000019",
            defaults={"kind": PropertySubject.Kind.PERSON, "name": "Иванов Иван Иванович",
                      "postal_address": "г. Краснодар, ул. Примерная, 5"},
        )
        K = PropertyPrevRecordCase.ObjectKind
        prev.open_case(subsystem, cadastral_number="23:43:0000010:501", object_kind=K.LAND,
                       address="г. Краснодар, СНТ «Демо», уч. 12", area=Decimal(600), identified_at=date(2026, 9, 1))
        second = prev.open_case(
            subsystem, cadastral_number="23:43:0000010:777", object_kind=K.BUILDING,
            address="г. Краснодар, ул. Примерная, 5", area=Decimal("84.2"), candidate=citizen,
            right_kind="собственности", right_document="Свидетельство о праве на наследство от 12.03.1996",
            identified_at=date(2026, 8, 3),
        )
        prev.advance(second, day=date(2026, 8, 10), note="Запросы в ФНС, ЗАГС, нотариат")
        prev.advance(second, day=date(2026, 9, 1), note="Проект решения размещён на сайте")
        self.stdout.write("  Демо-дела 518-ФЗ созданы")

    def _seed_demo_ops(self, subsystem):
        from datetime import timedelta

        from django.utils import timezone

        from delayu.models_property import (
            PropertyObject,
            PropertyPrevRecordCase,
            PropertyValue,
        )
        from delayu.models_property_ops import (
            PropertyEsuondBatch,
            PropertyHolderCampaign,
            PropertyHolderCampaignItem,
            PropertyInteragencyPacket,
            PropertyPublication,
            PropertyRevenuePlan,
            PropertySubjectWatch,
        )
        from delayu.models_property_trades import Auction
        from delayu.services import property_ops as ops
        from delayu.services import property_ops_esuond as esuond_ops
        from delayu.services import property_ops_extra as extra_ops
        from delayu.services import property_ops_finance as fin_ops

        year = timezone.localdate().year
        if PropertyRevenuePlan.objects.filter(subsystem=subsystem, year=year).exists():
            return
        registry = User.objects.filter(username="prop_registry").first()
        finance = User.objects.filter(username="prop_finance").first()
        legal = User.objects.filter(username="prop_legal").first()

        ops.refresh_all(subsystem, user=registry or finance)

        fin_ops.create_plan(
            subsystem, year,
            [
                {"group": "property", "kbk": "00000000000000000170", "label": "Аренда имущества казны",
                 "amount": Decimal("12500000")},
                {"group": "land", "kbk": "00000000000000000390", "label": "Аренда земельных участков",
                 "amount": Decimal("4800000")},
            ],
            user=finance or registry,
        )

        campaign = PropertyHolderCampaign.objects.create(
            subsystem=subsystem, year=year,
            title=f"Инвентаризация балансодержателей {year} г. (демо)",
            deadline=date(year, 6, 30), status=PropertyHolderCampaign.Status.DRAFT, author=registry,
        )
        school = PropertySubject.objects.filter(subsystem=subsystem, inn="2310900001").first()
        if school:
            objects = PropertyObject.objects.filter(
                subsystem=subsystem, holder=school, status=PropertyObject.Status.ACTIVE,
            ).order_by("reg_number")[:4]
            for obj in objects:
                balance = obj.values.filter(kind=PropertyValue.Kind.BALANCE).order_by("-date").first()
                residual = obj.values.filter(kind=PropertyValue.Kind.RESIDUAL).order_by("-date").first()
                PropertyHolderCampaignItem.objects.get_or_create(
                    campaign=campaign, object=obj,
                    defaults={
                        "holder": school,
                        "balance": balance.amount if balance else None,
                        "residual": residual.amount if residual else None,
                    },
                )

        tenant = PropertySubject.objects.filter(subsystem=subsystem, inn="2310900003").first()
        if tenant and not PropertySubjectWatch.objects.filter(subsystem=subsystem, subject=tenant).exists():
            PropertySubjectWatch.objects.create(
                subsystem=subsystem, subject=tenant, kind=PropertySubjectWatch.Kind.BANKRUPTCY,
                status=PropertySubjectWatch.Status.ACTIVE, stop_claims=False, stop_indexation=True,
                case_number="А40-00000/2025", note="Демо: наблюдение без блокировки претензий (контроль юротдела)",
                started_at=timezone.localdate(), author=legal, source="fedresurs_stub",
            )

        trade = Auction.objects.filter(subsystem=subsystem).order_by("-pk").first()
        if trade and not PropertyPublication.objects.filter(subsystem=subsystem, trade_id=trade.pk).exists():
            PropertyPublication.objects.create(
                subsystem=subsystem, kind=PropertyPublication.Kind.TRADE_NOTICE,
                title=f"Публикация извещения: {trade.title[:200]}",
                due_date=timezone.localdate() + timedelta(days=14), status=PropertyPublication.Status.PLANNED,
                trade_id=trade.pk, assignee=registry,
            )

        if not PropertyEsuondBatch.objects.filter(subsystem=subsystem, direction=PropertyEsuondBatch.Direction.EXPORT).exists():
            esuond_ops.build_export(subsystem)

        prev_case = PropertyPrevRecordCase.objects.filter(
            subsystem=subsystem, cadastral_number="23:43:0000010:777",
        ).first()
        if prev_case and not PropertyInteragencyPacket.objects.filter(subsystem=subsystem, prev_case=prev_case).exists():
            extra_ops.start_interagency_packet(
                subsystem, kind=PropertyInteragencyPacket.Kind.PREV518,
                title=f"Межведомственный пакет по делу 518-ФЗ (кадастр {prev_case.cadastral_number})",
                user=registry, prev_case=prev_case, subject=prev_case.candidate,
            )

        self.stdout.write("  Демо операционные процессы: очередь, план доходов, кампания, наблюдение, публикация, ЕСУОНД, межвед")
