"""Учебный контур архитектуры края и договоры КРТ для показа ИРГИГ."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from delayu.models import (
    ModuleCatalog,
    Organization,
    Role,
    RoleModulePermission,
    Subsystem,
    SubsystemMembership,
    SubsystemModule,
)
from delayu.models_irgig import (
    IrgigAgencyRequest,
    IrgigAssignment,
    IrgigCaseEvent,
    IrgigChannelExchange,
    IrgigKrtContract,
    IrgigKrtPaper,
    IrgigMuniPackage,
    IrgigNote,
    IrgigPzzDocument,
    IrgigWorkGroup,
)

User = get_user_model()

MODULES = (
    ("A01", "Сводка договоров КРТ", "analytics", 160),
    ("A02", "Договоры КРТ", "cases", 161),
)

CONTRACTS = (
    {
        "number": "КРТ-014",
        "title": "Восточный обход, участок 4",
        "municipality": "Краснодар",
        "holder": "Правообладатель А, пример",
        "stage": IrgigKrtContract.Stage.CONTRACT,
        "risk": IrgigKrtContract.Risk.SOON,
        "signed_on": None,
        "term_label": "9 дней до 70",
        "area_ha": "22.5",
        "housing_m2": 120000,
        "residents": 3400,
        "green_ha": "5.1",
        "obligations": "школа, детский сад",
        "irgig_task": "Собрать график к договору",
        "dept_note": "Решение о договоре ещё не подписано",
    },
    {
        "number": "КРТ-008",
        "title": "Квартал у набережной",
        "municipality": "Краснодар",
        "holder": "Правообладатель Б, пример",
        "stage": IrgigKrtContract.Stage.DPT,
        "risk": IrgigKrtContract.Risk.OK,
        "signed_on": date(2025, 11, 2),
        "term_label": "ДПТ, 4-й месяц из 6",
        "area_ha": "14.0",
        "housing_m2": 64000,
        "residents": 1800,
        "green_ha": "3.4",
        "obligations": "школа",
        "irgig_task": "Замечания к ДПТ собраны",
        "dept_note": "Договор от 02.11.2025, идёт ДПТ",
    },
    {
        "number": "КРТ-021",
        "title": "Склон у Мацесты",
        "municipality": "Сочи",
        "holder": "Правообладатель В, пример",
        "stage": IrgigKrtContract.Stage.AGENCIES,
        "risk": IrgigKrtContract.Risk.SOON,
        "signed_on": None,
        "term_label": "18 дней до 70",
        "area_ha": "9.6",
        "housing_m2": 41000,
        "residents": 1100,
        "green_ha": "2.8",
        "obligations": "не указаны",
        "irgig_task": "Ждём две позиции ведомств для свода",
        "dept_note": "Свод не закрыт, срок ещё есть",
    },
    {
        "number": "КРТ-003",
        "title": "Центральный квартал",
        "municipality": "Сочи",
        "holder": "Правообладатель Г, пример",
        "stage": IrgigKrtContract.Stage.WG,
        "risk": IrgigKrtContract.Risk.LATE,
        "signed_on": None,
        "term_label": "просрочка 6 дней",
        "area_ha": "6.2",
        "housing_m2": 28000,
        "residents": 760,
        "green_ha": "1.1",
        "obligations": "детский сад",
        "irgig_task": "Протокол рабочей группы не выпущен",
        "dept_note": "70 дней уже прошли, договора нет",
    },
    {
        "number": "КРТ-017",
        "title": "Южный район",
        "municipality": "Новороссийск",
        "holder": "Правообладатель Д, пример",
        "stage": IrgigKrtContract.Stage.NOTE,
        "risk": IrgigKrtContract.Risk.OK,
        "signed_on": None,
        "term_label": "41 день до 70",
        "area_ha": "11.8",
        "housing_m2": 52000,
        "residents": 1500,
        "green_ha": "2.2",
        "obligations": "школа",
        "irgig_task": "Черновик аналитической записки",
        "dept_note": "Записка ещё не на своде",
    },
    {
        "number": "КРТ-002",
        "title": "Восточная территория",
        "municipality": "Анапа",
        "holder": "Правообладатель Е, пример",
        "stage": IrgigKrtContract.Stage.ADDENDUM,
        "risk": IrgigKrtContract.Risk.OK,
        "signed_on": date(2024, 6, 12),
        "term_label": "доп. соглашение действует",
        "area_ha": "31.0",
        "housing_m2": 150000,
        "residents": 4200,
        "green_ha": "8.0",
        "obligations": "школа, сад, поликлиника",
        "irgig_task": "Проверить текст доп. соглашения",
        "dept_note": "Договор от 12.06.2024, есть доп. соглашение",
    },
    {
        "number": "КРТ-030",
        "title": "Толстый мыс",
        "municipality": "Геленджик",
        "holder": "Правообладатель Ж, пример",
        "stage": IrgigKrtContract.Stage.INTAKE,
        "risk": IrgigKrtContract.Risk.OK,
        "signed_on": None,
        "term_label": "62 дня до 70",
        "area_ha": "8.4",
        "housing_m2": 0,
        "residents": 0,
        "green_ha": "3.5",
        "obligations": "концепция на входе",
        "irgig_task": "Первичная оценка комплекта",
        "dept_note": "Заявление принято, концепция ещё не разобрана",
    },
    {
        "number": "КРТ-011",
        "title": "Северный квартал",
        "municipality": "Армавир",
        "holder": "Правообладатель З, пример",
        "stage": IrgigKrtContract.Stage.BUILD,
        "risk": IrgigKrtContract.Risk.OK,
        "signed_on": date(2023, 9, 1),
        "term_label": "реализация",
        "area_ha": "17.2",
        "housing_m2": 73000,
        "residents": 2100,
        "green_ha": "4.0",
        "obligations": "школа, сад",
        "irgig_task": "Сопровождение не требуется",
        "dept_note": "Договор от 01.09.2023, территория в реализации",
    },
    {
        "number": "КРТ-019",
        "title": "Музыкальный микрорайон",
        "municipality": "Краснодар",
        "holder": "Правообладатель И, пример",
        "stage": IrgigKrtContract.Stage.DPT,
        "risk": IrgigKrtContract.Risk.SOON,
        "signed_on": date(2025, 6, 1),
        "term_label": "ДПТ, 6-й месяц",
        "area_ha": "12.4",
        "housing_m2": 58000,
        "residents": 1600,
        "green_ha": "2.6",
        "obligations": "детский сад",
        "irgig_task": "Повторная проверка ДПТ",
        "dept_note": "Шесть месяцев ДПТ на исходе",
    },
    {
        "number": "КРТ-025",
        "title": "Южный склон",
        "municipality": "Новороссийск",
        "holder": "Правообладатель К, пример",
        "stage": IrgigKrtContract.Stage.WG,
        "risk": IrgigKrtContract.Risk.LATE,
        "signed_on": None,
        "term_label": "просрочка 4 дня",
        "area_ha": "7.1",
        "housing_m2": 30000,
        "residents": 820,
        "green_ha": "1.6",
        "obligations": "школа",
        "irgig_task": "Замечания заявителю не направлены",
        "dept_note": "Рабочая группа просрочена, договора нет",
    },
)


class Command(BaseCommand):
    help = "Контур архитектуры края: роли ИРГИГ и департамента, учебные договоры КРТ"

    def handle(self, *args, **options):
        subsystem, created = Subsystem.objects.update_or_create(
            code="arch-kk",
            defaults={
                "name": "Архитектура Краснодарского края",
                "description": "Контур ДАГ КК. Экраны ИРГИГ по договорам комплексного развития территорий.",
                "status": Subsystem.Status.ACTIVE,
                "primary_color": "#0d6a6a",
                "industry_template": "arch",
            },
        )
        self.stdout.write(("Создан" if created else "Обновлён") + f" контур {subsystem.name}")
        modules = self._modules(subsystem)
        orgs = self._orgs(subsystem)
        roles = self._roles(subsystem, modules)
        self._users(subsystem, orgs, roles)
        self._platform_admins(subsystem, orgs, roles)
        self._contracts(subsystem)
        self._desk(subsystem)
        self._facts(subsystem)
        self.stdout.write(self.style.SUCCESS("Контур архитектуры края готов."))
        self.stdout.write("  irgig / irgig — сотрудник ИРГИГ")
        self.stdout.write("  arch_dept / arch_dept — департамент архитектуры")
        self.stdout.write("  экран: /arch/")

    def _modules(self, subsystem):
        found = {}
        for code, name, group, sort_order in MODULES:
            module, _ = ModuleCatalog.objects.get_or_create(
                code=code,
                defaults={"name": name, "group": group, "is_core": False, "sort_order": sort_order, "is_active": True},
            )
            found[code] = module
        enabled = set(found)
        for module in ModuleCatalog.objects.all():
            SubsystemModule.objects.update_or_create(
                subsystem=subsystem,
                module=module,
                defaults={"enabled": module.code in enabled},
            )
        return found

    def _orgs(self, subsystem):
        specs = (
            ("irgig", "ГКУ КК «ИРГИГ»"),
            ("dag", "Департамент архитектуры Краснодарского края"),
        )
        orgs = {}
        for code, name in specs:
            orgs[code], _ = Organization.objects.update_or_create(
                subsystem=subsystem, code=code, defaults={"name": name, "is_active": True}
            )
        return orgs

    def _roles(self, subsystem, modules):
        specs = (
            ("arch_irgig", "Сотрудник ИРГИГ", False),
            ("arch_dept", "Департамент архитектуры", False),
            ("arch_admin", "Администратор", True),
        )
        roles = {}
        for code, name, is_admin in specs:
            roles[code], _ = Role.objects.update_or_create(
                subsystem=subsystem,
                code=code,
                defaults={"name": name, "is_system": True, "is_subsystem_admin": is_admin},
            )
        for role in roles.values():
            for module in modules.values():
                RoleModulePermission.objects.update_or_create(
                    role=role,
                    module=module,
                    defaults={"can_view": True, "can_create": False, "can_change": False, "can_delete": False},
                )
        return roles

    def _users(self, subsystem, orgs, roles):
        specs = (
            ("irgig", "Сотрудник", "ИРГИГ", "arch_irgig", "irgig"),
            ("arch_dept", "Сотрудник", "Департамента", "arch_dept", "dag"),
        )
        for username, first, last, role_code, org_code in specs:
            user, _ = User.objects.update_or_create(
                username=username,
                defaults={"email": f"{username}@arch-kk.local", "first_name": first, "last_name": last},
            )
            user.set_password(username)
            user.save(update_fields=["password", "email", "first_name", "last_name"])
            SubsystemMembership.objects.filter(user=user).update(is_default=False)
            SubsystemMembership.objects.update_or_create(
                user=user,
                subsystem=subsystem,
                organization=orgs[org_code],
                role=roles[role_code],
                defaults={"is_default": True},
            )

    def _platform_admins(self, subsystem, orgs, roles):
        """Суперпользователи уже ходят по другим контурам — архитектура должна быть в том же списке."""
        attached = 0
        for user in User.objects.filter(is_superuser=True, is_active=True):
            SubsystemMembership.objects.update_or_create(
                user=user,
                subsystem=subsystem,
                organization=orgs["dag"],
                role=roles["arch_admin"],
                defaults={"is_default": False},
            )
            attached += 1
        self.stdout.write(f"  администраторов платформы в списке контуров: {attached}")

    def _contracts(self, subsystem):
        IrgigKrtContract.objects.filter(subsystem=subsystem).delete()
        for row in CONTRACTS:
            payload = dict(row)
            payload["area_ha"] = Decimal(payload["area_ha"])
            payload["green_ha"] = Decimal(payload["green_ha"])
            IrgigKrtContract.objects.create(subsystem=subsystem, **payload)
        self.stdout.write(f"  договоров: {len(CONTRACTS)}")

    def _desk(self, subsystem):
        IrgigPzzDocument.objects.filter(subsystem=subsystem).delete()
        IrgigNote.objects.filter(subsystem=subsystem).delete()
        IrgigAssignment.objects.filter(subsystem=subsystem).delete()
        IrgigAgencyRequest.objects.filter(subsystem=subsystem).delete()
        IrgigMuniPackage.objects.filter(subsystem=subsystem).delete()
        IrgigChannelExchange.objects.filter(subsystem=subsystem).delete()
        for row in (
            ("ПЗЗ-КРД-12", "Краснодар", "Правила землепользования и застройки", "4", "flk", True, False, False, "", "Повторно смотрим только растр и семантику версии 4"),
            ("ПЗЗ-СОЧ-07", "Сочи", "Правила землепользования и застройки", "2", "remarks", False, False, False, "пересмотр просрочен", "Комплект вернулся без вектора"),
            ("ПЗЗ-АНА-03", "Анапа", "Правила землепользования и застройки", "1", "review", True, True, True, "пересмотр через 11 месяцев", "ФЛК пройден, идёт экспертиза"),
            ("ПЗЗ-НВР-05", "Новороссийск", "Правила землепользования и застройки", "6", "approved", True, True, True, "актуален", "Утверждён, в реестре края"),
        ):
            IrgigPzzDocument.objects.create(
                subsystem=subsystem,
                number=row[0], municipality=row[1], title=row[2], version=row[3], status=row[4],
                vector_ok=row[5], raster_ok=row[6], semantics_ok=row[7], review_label=row[8], note=row[9],
            )
        for row in (
            ("КРТ-021", "Концепция склона у Мацесты", "note", "case", "Застройка склона, транспорт", "Нет расчёта жителей", ""),
            ("КРТ-014", "Восточный обход, участок 4", "svod", "norms", "Социальная инфраструктура", "Школа и сад есть в обязательствах", "нормы ещё не подставлены"),
            ("КРТ-003", "Центральный квартал", "svod", "ready", "Срок договора", "Просрочка 6 дней", "выгрузка в ДАГ подготовлена"),
        ):
            IrgigNote.objects.create(
                subsystem=subsystem,
                number=row[0], title=row[1], kind=row[2], status=row[3],
                typical=row[4], individual=row[5], norms=row[6],
            )
        for row in (
            ("Вх-104", "Запрос позиции по КРТ-014", "Департамент архитектуры", "завтра", "work", "ИРГИГ"),
            ("Вх-098", "Повтор комплекта ПЗЗ Сочи", "Администрация Сочи", "срок вышел", "late", "ИРГИГ"),
            ("Вх-091", "Сводка по ПЗЗ Анапы", "Отдел ПЗЗ", "исполнено", "done", "ИРГИГ"),
        ):
            IrgigAssignment.objects.create(
                subsystem=subsystem,
                number=row[0], title=row[1], source=row[2], due_label=row[3], status=row[4], owner=row[5],
            )
        for row in (
            {
                "case_number": "КРТ-021",
                "agency": "Отдел транспорта ДАГ",
                "lane": "dag",
                "term_days": 10,
                "status": "answered",
                "subject": "Хватает ли улично-дорожной сети",
                "request_text": "Дело КРТ-021, Сочи, склон у Мацесты. Институту для свода нужна позиция отдела: выдерживает ли улично-дорожная сеть концепцию. Срок 10 дней. Учебный запрос, в отдел не отправлен.",
                "position": "Замечаний к улично-дорожной сети нет",
                "sent_on": date(2026, 11, 20),
                "answered_on": date(2026, 11, 27),
            },
            {
                "case_number": "КРТ-021",
                "agency": "Министерство природных ресурсов края",
                "lane": "agency",
                "term_days": 30,
                "status": "wait",
                "subject": "Ограничения для склона",
                "request_text": "Дело КРТ-021. Нужна позиция: есть ли природные ограничения, из-за которых концепцию нельзя выносить на рабочую группу. Срок 30 дней. Учебный запрос, в министерство не отправлен.",
                "position": "",
                "sent_on": date(2026, 10, 20),
                "answered_on": None,
            },
            {
                "case_number": "КРТ-021",
                "agency": "Министерство строительства края",
                "lane": "agency",
                "term_days": 30,
                "status": "escalated",
                "subject": "Нагрузка на социальную инфраструктуру",
                "request_text": "Дело КРТ-021. Для свода нужна позиция по нагрузке на школу и сад. Срок 30 дней вышел, позиции нет. Учебный запрос, в министерство не отправлен.",
                "position": "",
                "sent_on": date(2026, 10, 1),
                "answered_on": None,
            },
            {
                "case_number": "КРТ-014",
                "agency": "Отдел градостроительства ДАГ",
                "lane": "dag",
                "term_days": 10,
                "status": "sent",
                "subject": "Можно ли закрывать свод по школе и саду",
                "request_text": "Дело КРТ-014, Краснодар, Восточный обход. Школа и сад уже есть в обязательствах. Институту нужна позиция отдела: хватает ли этого, чтобы закрыть свод. Срок 10 дней. Учебный запрос, в отдел не отправлен.",
                "position": "",
                "sent_on": date(2026, 12, 1),
                "answered_on": None,
            },
            {
                "case_number": "КРТ-003",
                "agency": "Отдел градостроительства ДАГ",
                "lane": "dag",
                "term_days": 10,
                "status": "escalated",
                "subject": "Можно ли выносить договор",
                "request_text": "Дело КРТ-003, Сочи, центральный квартал. 70 дней на договор уже прошли, протокол рабочей группы не выпущен. Нужна позиция: выносить ли договор или вернуть на рабочую группу. Учебный запрос, в отдел не отправлен.",
                "position": "",
                "sent_on": date(2026, 9, 20),
                "answered_on": None,
            },
            {
                "case_number": "КРТ-008",
                "agency": "Министерство строительства края",
                "lane": "agency",
                "term_days": 30,
                "status": "answered",
                "subject": "Срок документации по планировке",
                "request_text": "Дело КРТ-008, договор заключён, идёт ДПТ. Институту нужна позиция: состав документации достаточен и 6 месяцев ещё не вышли. Учебный запрос, в министерство не отправлен.",
                "position": "Учебная позиция: замечаний к составу нет, срок ДПТ ещё идёт.",
                "sent_on": date(2026, 8, 9),
                "answered_on": date(2026, 8, 25),
            },
        ):
            IrgigAgencyRequest.objects.create(subsystem=subsystem, **row)
        for row in (
            ("Сочи", "ПЗЗ, версия 2", "ПЗЗ", "remarks", "Нет векторного файла, растр низкого качества", "Верните вектор и таблицу атрибутов"),
            ("Краснодар", "Заявление по Восточному обходу", "КРТ", "accepted", "Заявление и концепция на месте", "Принято в дело КРТ-014"),
            ("Армавир", "Проект набережной", "Благоустройство", "check", "Комплект на проверке чек-листа", ""),
            ("Новороссийск", "ПЗЗ, версия 6", "ПЗЗ", "received", "Только что поступило", ""),
        ):
            IrgigMuniPackage.objects.create(
                subsystem=subsystem,
                municipality=row[0], subject=row[1], kind=row[2], status=row[3], completeness=row[4], remark=row[5],
            )
        for row in (
            ("smev", "ЕГРН", "Участок Восточного обхода", "КРТ-014", "draft", "Вид сведений: выписка об объекте", ""),
            ("smev", "ЕГРЮЛ", "Правообладатель А, пример", "КРТ-014", "received", "Запрос выписки", "Учебный ответ: организация действующая"),
            ("rgis", "РГИС Краснодарского края", "Слой ПЗЗ Краснодара, версия 4", "ПЗЗ-КРД-12", "sent", "Пакет слоя на публикацию", ""),
            ("rgis", "РГИС Краснодарского края", "Растр ПЗЗ Сочи", "ПЗЗ-СОЧ-07", "rejected", "Пакет растра", "Возврат: качество растра не проходит проверку"),
            ("gisogd", "ГИСОГД Краснодарского края", "ПЗЗ Новороссийска", "ПЗЗ-НВР-05", "received", "Единая форма загрузки", "Размещён"),
            ("gisogd", "ГИСОГД Краснодарского края", "ПЗЗ Сочи", "ПЗЗ-СОЧ-07", "rejected", "Единая форма загрузки", "Возврат: нет семантики, требования ДАГ не выполнены"),
            ("gisogd", "ГИСОГД Краснодарского края", "ДПТ квартала у набережной", "КРТ-008", "sent", "Документ ДПТ в очереди размещения", ""),
        ):
            IrgigChannelExchange.objects.create(
                subsystem=subsystem,
                channel=row[0], system_name=row[1], subject=row[2], related=row[3],
                status=row[4], request_note=row[5], response_note=row[6],
            )
        self.stdout.write("  процессы опроса и обмены: загружены")

    def _facts(self, subsystem):
        places = {
            "Краснодар": (45.035, 38.976),
            "Сочи": (43.585, 39.723),
            "Новороссийск": (44.723, 37.769),
            "Анапа": (44.895, 37.316),
            "Армавир": (45.001, 41.132),
            "Геленджик": (44.561, 38.077),
        }
        opened = {
            "КРТ-014": date(2026, 10, 9),
            "КРТ-003": date(2026, 9, 24),
            "КРТ-025": date(2026, 9, 26),
            "КРТ-021": date(2026, 10, 18),
        }
        for index, row in enumerate(IrgigKrtContract.objects.filter(subsystem=subsystem)):
            lat, lng = places.get(row.municipality, (45.04, 39.0))
            row.lat = Decimal(str(lat + index * 0.02))
            row.lng = Decimal(str(lng + index * 0.02))
            row.opened_on = opened.get(row.number) or date(2026, 11, 1)
            if row.signed_on and row.opened_on > row.signed_on:
                row.opened_on = row.signed_on - timedelta(days=40 + index * 5)
            row.origin = "sample"
            if row.stage == IrgigKrtContract.Stage.DPT and row.number == "КРТ-008":
                row.dpt_started_on = date(2026, 8, 9)
            elif row.stage == IrgigKrtContract.Stage.DPT:
                row.dpt_started_on = date(2026, 6, 22)
            if row.number == "КРТ-008":
                row.good_faith = "отметка есть"
                row.good_faith_source = "учебная карточка, не официальный реестр"
            row.save()
        IrgigAssignment.objects.filter(subsystem=subsystem, number="Вх-104").update(due_on=date(2026, 12, 10))
        IrgigAssignment.objects.filter(subsystem=subsystem, number="Вх-098").update(due_on=date(2026, 11, 20))
        IrgigAssignment.objects.filter(subsystem=subsystem, number="Вх-091").update(due_on=date(2026, 11, 1))
        IrgigPzzDocument.objects.filter(subsystem=subsystem, number="ПЗЗ-КРД-12").update(
            changed_raster=True, changed_semantics=True, attributes_ok=False,
            rgis_status="пакет слоя отправлен", gml_ready=False,
            lat=Decimal("45.04"), lng=Decimal("38.98"),
            review_due=date(2026, 12, 20),
        )
        IrgigPzzDocument.objects.filter(subsystem=subsystem, number="ПЗЗ-СОЧ-07").update(
            changed_vector=True, changed_raster=True, changed_semantics=True, attributes_ok=False,
            rgis_status="возврат: качество растра", gml_ready=False,
            nspd_note="расхождение границы с НСПД, контур ГИСОГД не менялся",
            lat=Decimal("43.60"), lng=Decimal("39.73"),
            review_due=date(2026, 11, 15),
        )
        IrgigPzzDocument.objects.filter(subsystem=subsystem, number="ПЗЗ-АНА-03").update(
            attributes_ok=True, lat=Decimal("44.90"), lng=Decimal("37.32"),
            review_due=date(2027, 11, 9),
        )
        IrgigPzzDocument.objects.filter(subsystem=subsystem, number="ПЗЗ-НВР-05").update(
            attributes_ok=True, gml_ready=True, rgis_status="не публиковался отдельно",
            lat=Decimal("44.72"), lng=Decimal("37.77"),
        )
        IrgigMuniPackage.objects.filter(subsystem=subsystem, municipality="Сочи").update(case_number="КРТ-003")
        IrgigMuniPackage.objects.filter(subsystem=subsystem, municipality="Краснодар").update(case_number="КРТ-014")
        IrgigMuniPackage.objects.filter(subsystem=subsystem, municipality="Армавир").update(case_number="КРТ-002")
        IrgigMuniPackage.objects.filter(subsystem=subsystem, municipality="Новороссийск").update(case_number="КРТ-025")
        IrgigKrtPaper.objects.filter(subsystem=subsystem).delete()
        IrgigWorkGroup.objects.filter(subsystem=subsystem).delete()
        IrgigCaseEvent.objects.filter(subsystem=subsystem).delete()
        for row in (
            ("КРТ-014", "decision", "Решение о КРТ, учебное", "проект"),
            ("КРТ-014", "contract", "Договор, ещё не подписан", "готовится"),
            ("КРТ-008", "contract", "Договор от 02.11.2025", "заключён"),
            ("КРТ-008", "addendum", "Дополнительное соглашение", "не требуется"),
            ("КРТ-008", "operator", "Соглашение с оператором", "нет"),
        ):
            IrgigKrtPaper.objects.create(
                subsystem=subsystem, case_number=row[0], kind=row[1], title=row[2], status=row[3]
            )
        IrgigWorkGroup.objects.create(
            subsystem=subsystem, case_number="КРТ-003",
            agenda="Центральный квартал, учебная повестка",
            protocol="",
            remark="Протокол рабочей группы не выпущен",
            remark_closed=False,
        )
        IrgigWorkGroup.objects.create(
            subsystem=subsystem, case_number="КРТ-025",
            agenda="Южный склон",
            protocol="",
            remark="Замечания заявителю не направлены",
            remark_closed=False,
        )
        IrgigCaseEvent.objects.create(
            subsystem=subsystem, case_number="КРТ-014", actor="посев",
            action="Дело открыто", comment="учебная запись",
        )
        self.stdout.write("  часы, карта, документы 13.1: загружены")
