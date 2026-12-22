"""Шаблоны файлов, которые система собирает. Текст правится в редакторе форм."""
from __future__ import annotations

from delayu.models import PrintTemplate

HINT = (
    "# Первая строка — название в файле. Дальше по одной подписи колонки.\n"
    "# Число подписей должно совпадать с числом колонок, иначе останутся исходные.\n"
)

MFC_CODE = "uzhv_mfc_registry"

MFC_BODY = """# Бланк расписки в МФЦ. Абзацы разделены пустой строкой.
# {{transfer_on}} — дата передачи. Строка «Колонки:» — четыре поля таблицы: номер, номер МФЦ, заявитель, приложение.

ПРИЛОЖЕНИЕ № 1

к Порядку взаимодействия отраслевых, функциональных и территориальных органов администрации муниципального образования город Краснодар, участвующих в предоставлении муниципальных (государственных) услуг, и муниципального казённого учреждения муниципального образования город Краснодар «Краснодарский городской многофункциональный центр по предоставлению государственных и муниципальных услуг» при передаче документов заявителей

РЕЕСТР
передаваемых пакетов документов

{{transfer_on}} из управления по жилищным вопросам администрации муниципального образования город Краснодар в МФЦ переданы следующие пакеты документов:

Колонки: № п/п; Регистрационный номер МФЦ; ФИО заявителя; Приложение

Документы передал работник органа администрации ______________________________________
(ФИО, подпись, дата, время передачи)

Документы получил работник МФЦ ______________________________________
(ФИО, подпись, дата, время передачи)

Документы получил работник МФЦ по месту нахождения отдела МФЦ ______________________________________
(ФИО, подпись, дата, время передачи)
"""

TABLES: list[tuple[str, str, str, list[str]]] = [
    ("uzhv_report_otch-1", "ОТЧ-1 — Список на учёте", "ОТЧ-1 — Список на учёте", ["№ п/п", "ФИО", "СНИЛС", "Номер дела", "Категория", "Дата постановки", "Очерёдность", "Статус", "Исполнитель"]),
    ("uzhv_report_otch-2", "ОТЧ-2 — Предоставление жилья", "ОТЧ-2 — Предоставление жилья", ["№ п/п", "Ф.И.О. нанимателя", "Адрес помещения", "Площадь", "Комнат", "Вид фонда", "Вид договора", "Дата договора", "Номер договора", "Срок действия"]),
    ("uzhv_report_otch-3", "ОТЧ-3 — Договоры (Горжилхоз)", "ОТЧ-3 — Договоры (Горжилхоз)", ["№ п/п", "Тип договора", "Номер договора", "Дата заключения", "Фамилия", "Имя", "Отчество", "Адрес ОЖФ"]),
    ("uzhv_report_otch-4", "ОТЧ-4 — Результаты проверок", "ОТЧ-4 — Результаты проверок", ["№ проверки", "Тип", "Объект", "Адрес/наименование", "Предмет", "Дата", "Статус", "Нарушения", "Предписаний об устранении", "Протоколы АП", "№ предписания на проверку", "План"]),
    ("uzhv_report_otch-5", "ОТЧ-5 — Обращения", "ОТЧ-5 — Обращения", ["Показатель", "Значение"]),
    ("uzhv_report_otch-6", "ОТЧ-6 — Движение жилфонда", "ОТЧ-6 — Движение жилищного фонда", ["№ п/п", "Адрес МКД", "№ помещения", "Общая площадь, м²", "Число комнат", "Состояние на начало периода", "Поступило за период", "Выбыло за период", "Состояние на конец периода", "№ договора", "Ф.И.О. нанимателя", "Дата договора / расторжения", "Вид договора", "Примечание"]),
    ("uzhv_report_otch-7", "ОТЧ-7 — Дети-сироты", "ОТЧ-7 — Дети-сироты", ["№ дела", "ФИО", "Статус реализации прав", "№ решения Минтруда", "Дата решения", "Примечание"]),
    ("uzhv_report_otch-8", "ОТЧ-8 — Межведомственные запросы", "ОТЧ-8 — Межведомственные запросы", ["№ запроса", "Тип", "Адресат", "Канал", "Тема", "ФИО / дело", "Отправлен", "Срок ответа", "Ответ получен", "Статус", "Результат"]),
    ("uzhv_report_otch-9", "ОТЧ-9 — Расселение аварийного фонда", "ОТЧ-9 — Переселение аварийного жилого фонда", ["№ п/п", "Адрес МКД", "Кадастровый номер", "Год постройки", "Этажность", "Общая площадь МКД, м²", "Число жилых помещений", "Численность проживающих", "Состояние МКД", "Включён в программу № 4779", "Статус расселения", "Примечание"]),
    ("uzhv_report_otch-10", "ОТЧ-10 — Исполнение предписаний", "ОТЧ-10 — Исполнение предписаний", ["Раздел", "№", "Проверка", "Объект / ответчик", "Срок / заседание", "Статус", "Исполнено", "УФССП / примечание"]),
    ("uzhv_report_unfit-premises", "Непригодные помещения", "Непригодные помещения", ["№ п/п", "Адрес МКД", "№ помещения", "Площадь, м²", "№ акта / решения", "Дата признания", "Основание", "Пригодность по назначению", "Спец. (сироты)"]),
    ("uzhv_report_workload", "Нагрузка по исполнителям", "Нагрузка по исполнителям", ["Исполнитель", "Дела в работе", "Обращения в работе", "Проср. обращения", "Проср. предписания", "Проср. межвед.", "Итого просрочено"]),
    ("uzhv_export_overdue", "Просрочки", "Просрочки", ["Тип", "Событие", "Срок", "Дней просрочки", "Исполнитель"]),
    ("uzhv_export_deadlines", "Сроки", "Сроки", ["Дата", "Тип", "Событие", "Просрочено"]),
    ("uzhv_export_cases", "Выгрузка учётных дел", "Выгрузка учётных дел", ["Номер", "Гражданин", "Категория", "Статус", "На учёте с", "Очерёдность", "Исполнитель"]),
    ("uzhv_export_appeals", "Выгрузка обращений", "Выгрузка обращений", ["Номер", "Тема", "Заявитель", "Дело", "Поступило", "Срок ответа", "Статус", "Исполнитель"]),
    ("uzhv_export_inspections", "Выгрузка проверок", "Выгрузка проверок", ["№ проверки", "Тип", "Объект", "Предмет", "Дата", "Инспектор", "Статус", "Нарушения"]),
    ("uzhv_export_interagency", "Выгрузка межведомственных запросов", "Выгрузка межведомственных запросов", ["№ запроса", "Тип", "Адресат", "Тема", "Дело", "Отправлен", "Срок", "Статус"]),
    ("uzhv_export_contracts", "Выгрузка договоров", "Выгрузка договоров", ["Номер", "Тип", "Гражданин", "Помещение", "МКД", "Заключён", "Действует до", "Статус"]),
    ("uzhv_export_prescriptions", "Выгрузка предписаний", "Выгрузка предписаний", ["№ предписания", "Проверка", "Объект", "Выдано", "Срок", "Статус", "Содержание"]),
    ("uzhv_export_court_cases", "Выгрузка судебных дел", "Выгрузка судебных дел", ["№ дела", "Суд", "Ответчик", "Заседание", "Проверка", "Статус", "Адрес проверки"]),
    ("uzhv_export_citizens", "Выгрузка граждан", "Выгрузка граждан", ["ФИО", "СНИЛС", "Дата рождения", "Телефон", "E-mail", "Адрес", "Дел"]),
    ("uzhv_export_young_families", "Выгрузка молодых семей", "Выгрузка молодых семей", ["Дело", "Заявитель", "Супруг(а)", "Детей", "Программа", "Критерии", "Дата брака"]),
    ("uzhv_export_orphans", "Выгрузка детей-сирот", "Выгрузка детей-сирот", ["Дело", "Гражданин", "№ решения Минтруда", "Дата решения", "Статус"]),
    ("uzhv_export_admin_protocols", "Выгрузка протоколов", "Выгрузка протоколов", ["№ протокола", "Дата", "Проверка", "Статья", "Лицо", "Штраф", "Статус"]),
]


def _body(title: str, headers: list[str]) -> str:
    return HINT + title + "\n" + "\n".join(headers) + "\n"


def _lines(body: str) -> list[str]:
    lines = []
    for raw in (body or "").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def ensure_generated_file_templates(subsystem) -> None:
    PrintTemplate.objects.get_or_create(
        subsystem=subsystem,
        code=MFC_CODE,
        defaults={
            "name": "Реестр передаваемых документов в МФЦ",
            "body": MFC_BODY,
            "is_active": True,
        },
    )
    for code, name, title, headers in TABLES:
        PrintTemplate.objects.get_or_create(
            subsystem=subsystem,
            code=code,
            defaults={"name": name, "body": _body(title, headers), "is_active": True},
        )


def _template(subsystem, code: str):
    if subsystem is None:
        return None
    ensure_generated_file_templates(subsystem)
    return PrintTemplate.objects.filter(subsystem=subsystem, code=code, is_active=True).first()


def table_labels(subsystem, code: str, default_title: str, default_headers: list) -> tuple[str, list]:
    tpl = _template(subsystem, code)
    headers = [str(item) for item in default_headers]
    if not tpl:
        return default_title, headers
    lines = _lines(tpl.body)
    if not lines:
        return default_title, headers
    title = lines[0]
    custom = lines[1:]
    if len(custom) != len(headers):
        return title, headers
    return title, custom


def apply_headers(subsystem, code: str, title: str, rows: list[list]) -> str:
    if not rows:
        return title
    new_title, headers = table_labels(subsystem, code, title, rows[0])
    rows[0] = headers
    return new_title


def column_labels(subsystem, code: str) -> list[str] | None:
    tpl = _template(subsystem, code)
    if not tpl:
        return None
    lines = _lines(tpl.body)
    if len(lines) < 2:
        return None
    return lines[1:]


def file_title(subsystem, code: str, default: str) -> str:
    tpl = _template(subsystem, code)
    if not tpl:
        return default
    lines = _lines(tpl.body)
    return lines[0] if lines else default


def mfc_layout(subsystem, transfer_on) -> dict:
    tpl = _template(subsystem, MFC_CODE) if subsystem is not None else None
    body = tpl.body if tpl else MFC_BODY
    blocks = []
    current: list[str] = []
    columns = ["№ п/п", "Регистрационный номер МФЦ", "ФИО заявителя", "Приложение"]
    for raw in body.splitlines():
        if raw.strip().startswith("#"):
            continue
        if not raw.strip():
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            continue
        if raw.strip().lower().startswith("колонки:"):
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            parts = [part.strip() for part in raw.split(":", 1)[1].split(";") if part.strip()]
            if len(parts) == 4:
                columns = parts
            continue
        current.append(raw.rstrip())
    if current:
        blocks.append("\n".join(current).strip())
    blocks = [block for block in blocks if block]
    stamp = transfer_on.strftime("%d.%m.%Y")
    blocks = [block.replace("{{transfer_on}}", stamp) for block in blocks]
    while len(blocks) < 5:
        blocks.append("")
    return {
        "title": blocks[0],
        "intro": blocks[1],
        "heading": blocks[2],
        "lead": blocks[3],
        "columns": columns,
        "footer": blocks[4:],
    }
