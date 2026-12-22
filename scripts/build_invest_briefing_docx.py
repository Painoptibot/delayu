# -*- coding: utf-8 -*-
"""Generate Word briefing note for Invest contour go-live meeting."""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "word"
ASSETS = OUT / "assets"

COLOR_PRIMARY = RGBColor(0x1A, 0x47, 0x7A)
COLOR_MUTED = RGBColor(0x5A, 0x5A, 0x5A)
COLOR_TABLE_HEADER = "1A477A"
COLOR_TABLE_ALT = "F2F6FA"


def set_cell_shading(cell, fill_hex: str) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill_hex)
    shd.set(qn("w:val"), "clear")
    tc_pr.append(shd)


def setup_styles(doc: Document) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.font.color.rgb = RGBColor(0x33, 0x33, 0x33)
    for level, size in [(1, 16), (2, 13), (3, 12)]:
        h = doc.styles[f"Heading {level}"]
        h.font.name = "Calibri"
        h.font.bold = True
        h.font.size = Pt(size)
        h.font.color.rgb = COLOR_PRIMARY


def add_footer(doc: Document, text: str) -> None:
    section = doc.sections[0]
    footer = section.footer
    p = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(text)
    run.font.size = Pt(9)
    run.font.color.rgb = COLOR_MUTED


def add_para(doc: Document, text: str, *, bold: bool = False) -> None:
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.bold = bold
    r.font.name = "Calibri"
    r.font.size = Pt(11)


def add_bullets(doc: Document, items: list[str]) -> None:
    for item in items:
        p = doc.add_paragraph(item, style="List Bullet")
        for run in p.runs:
            run.font.name = "Calibri"
            run.font.size = Pt(11)


def add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = h
        set_cell_shading(hdr[i], COLOR_TABLE_HEADER)
        for p in hdr[i].paragraphs:
            for run in p.runs:
                run.bold = True
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                run.font.size = Pt(10)
                run.font.name = "Calibri"
    for ri, row in enumerate(rows):
        cells = table.rows[ri + 1].cells
        for ci, val in enumerate(row):
            cells[ci].text = val
            if ri % 2 == 1:
                set_cell_shading(cells[ci], COLOR_TABLE_ALT)
            for p in cells[ci].paragraphs:
                for run in p.runs:
                    run.font.size = Pt(9)
                    run.font.name = "Calibri"
    doc.add_paragraph()


def add_image(doc: Document, path: Path, caption: str) -> None:
    if not path.exists():
        add_para(doc, f"[Иллюстрация не найдена: {path.name}]", bold=True)
        return
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run()
    run.add_picture(str(path), width=Inches(6.2))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = cap.add_run(caption)
    r.italic = True
    r.font.size = Pt(9)
    r.font.color.rgb = COLOR_MUTED


def build() -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    doc = Document()
    setup_styles(doc)
    for section in doc.sections:
        section.top_margin = Cm(2)
        section.bottom_margin = Cm(2)
        section.left_margin = Cm(2.5)
        section.right_margin = Cm(2)
    add_footer(
        doc,
        "Пояснительная записка · Инвестконтур Кубани · ДелаЮ · июль 2026 · конф. для служебного пользования по решению заказчика",
    )

    t = doc.add_paragraph()
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = t.add_run("ПОЯСНИТЕЛЬНАЯ ЗАПИСКА")
    r.bold = True
    r.font.size = Pt(22)
    r.font.color.rgb = COLOR_PRIMARY

    s = doc.add_paragraph()
    s.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rs = s.add_run(
        "О готовности и запуске подсистемы «Инвестконтур Кубани»\n"
        "(платформа «ДелаЮ», правообладатель ЮГИт)"
    )
    rs.font.size = Pt(13)
    rs.font.color.rgb = COLOR_PRIMARY

    for line in (
        "Адресат: руководитель департамента (экономика / инвестиции)",
        "Дата: июль 2026  ·  Версия: 1.0",
    ):
        m = doc.add_paragraph()
        m.alignment = WD_ALIGN_PARAGRAPH.CENTER
        mr = m.add_run(line)
        mr.font.size = Pt(10)
        mr.font.color.rgb = COLOR_MUTED

    doc.add_paragraph()
    add_para(
        doc,
        "Документ описывает текущую реализацию, технические и организационные меры "
        "ввода в эксплуатацию, порядок подключения СМЭВ и иных внешних сервисов, "
        "сроки первого этапа и ответы на типовые вопросы руководства.",
    )

    doc.add_heading("0. Резюме для руководителя", level=1)
    add_table(
        doc,
        ["Вопрос", "Ответ"],
        [
            [
                "Что уже есть?",
                "Рабочий контур: проекты, инвесторы, площадки, карта МНП, пакет, "
                "передачи, импорт МО, дашборд, СМЭВ-консоль, открытые данные, автоматизация.",
            ],
            [
                "Можно ли без СМЭВ и Битрикс?",
                "Да. Этап 1 — самостоятельный контур; внешние каналы — задел (mock/sandbox).",
            ],
            [
                "Что нужно для запуска?",
                "Сервер, роли, пилотные данные, регламенты, обучение, акт опытной эксплуатации.",
            ],
            [
                "Срок этапа 1",
                "6–8 недель до промышленного запуска контура; интеграции — отдельно 2–6 мес.",
            ],
            [
                "Главный риск",
                "Ожидание сразу «живых» СМЭВ/РГИС без доступов; размытие границы этапа 1.",
            ],
        ],
    )

    doc.add_heading("1. Текущая реализация системы", level=1)
    doc.add_heading("1.1. Назначение", level=2)
    add_para(
        doc,
        "«Инвестконтур Кубани» — подсистема invest-kk на платформе «ДелаЮ» для единого учёта "
        "и сопровождения инвестиционных проектов края: Департамент (сопровождение), "
        "Агентство (привлечение), муниципалитеты (актуализация площадок и импорт).",
    )
    doc.add_heading("1.2. Архитектура", level=2)
    add_image(
        doc,
        ASSETS / "invest-architecture-briefing.png",
        "Рисунок 1. Архитектура: участники → подсистема → внешние каналы",
    )

    doc.add_heading("1.3. Функционал и статус", level=2)
    add_table(
        doc,
        ["Блок", "Возможности", "Статус"],
        [
            ["Проекты / инвесторы", "Реестр, стадии двух воронок, канбан, пакет, проверка ИНН", "В работе"],
            ["Площадки / карта", "Реестр, бронь, Яндекс.Карты + генплан МНП", "МНП — live"],
            ["Выкопировки / ФГИС ТП", "Геометрия, зоны МНП; реестр ФГИС ТП", "Demo / mock"],
            ["СМЭВ", "Консоль, протокол, эмуляция ЕГРН/ИСОГД/РГИС", "Mock"],
            ["Открытые данные", "Каталог и прогон KYC/площадки", "Mock-first"],
            ["Передачи / импорт / дашборд", "Handoff, Excel МО, SLA и выгрузки", "В работе"],
            ["Битрикс24", "Webhook + outbound в песочнице", "Sandbox"],
            ["РГИС / ИСОГД / Фокус", "Слоты пакета / stub-флаги", "План"],
        ],
    )
    add_para(
        doc,
        "Вне границы этапа 1: живой шлюз СМЭВ, боевой дуплекс Битрикс, коннекторы РГИС/ИСОГД, "
        "API Контур.Фокус, публичный ЛК инвестора, GIS-редактор.",
        bold=False,
    )

    doc.add_heading("2. Технические меры для запуска в департаменте", level=1)
    add_bullets(
        doc,
        [
            "Размещение: Ubuntu 24.04 (или ОС заказчика), PostgreSQL 16, Nginx, HTTPS, backup БД/media "
            "(ориентир — docs/deploy-ubuntu-2404.md).",
            "Сеть: исходящий доступ к МНП и Яндекс.Картам; отдельные каналы под СМЭВ/РГИС по регламенту.",
            "Секреты в .env: POSTGRES_*, YANDEX_MAPS_API_KEY, INVEST_MNP_*; Битрикс — в админке автоматизации.",
            "migrate + seed_invest_kk; организации Департамента, Агентства, пилотных МО; роли и УЗ.",
            "До готовности внешних доступов: sandbox=True, smev_mock=True, opendata_mock=True.",
            "Sync МНП по региону КК, мониторинг healthcheck, аудит действий, регламент доступа вендора.",
            "Миграция данных: шаблон Excel/импорт МО, нормализация кадастров и ИНН, владелец мастер-данных.",
        ],
    )

    doc.add_heading("3. Организационные меры (департамент и агентство)", level=1)
    add_table(
        doc,
        ["Роль", "Org", "Ответственность"],
        [
            ["Функциональный заказчик", "Департамент", "Приоритеты, приёмка, регламенты"],
            ["Воронка привлечения", "Агентство", "Проекты, пакет, handoff"],
            ["Воронка сопровождения", "Департамент", "Accept/return, SLA"],
            ["Территориальный контур", "МО (пилот)", "Площадки, импорт"],
            ["Админ подсистемы", "ИТ + вендор", "Пользователи, флаги, справочники"],
        ],
    )
    add_para(doc, "Регламенты до промышленного запуска:", bold=True)
    add_bullets(
        doc,
        [
            "Стадии и критерии перехода; handoff и обязательные пункты пакета; бронь площадок.",
            "Импорт МО: периодичность и запрет «тихого» overwrite.",
            "До live СМЭВ ответы консоли не являются юридически значимыми выписками.",
            "Обучение трёх контуров; чемпионы в каждой org; акт опытной эксплуатации.",
        ],
    )

    doc.add_heading("4. Подключение к СМЭВ и внешним сервисам", level=1)
    add_image(
        doc,
        ASSETS / "invest-integrations-briefing.png",
        "Рисунок 2. Карта внешних сервисов и статусов подключения",
    )
    add_para(
        doc,
        "Общий принцип: орг. доступ → адаптер → перевод флага mock/sandbox → live → приёмка.",
    )
    add_table(
        doc,
        ["Сервис", "Сейчас", "Для боя"],
        [
            ["СМЭВ", "Mock-консоль", "Участник, УКЭП, шлюз, вид сведений, smev_live"],
            ["Битрикс24", "Sandbox", "URL/токен, маппинг, выключить sandbox после UAT"],
            ["МНП", "Live", "Сеть + sync + мониторинг"],
            ["Открытые данные", "Mock-first", "Политика ИБ + opendata_live точечно"],
            ["РГИС / ИСОГД", "Stub", "API/вид сведений, флаг коннектора"],
            ["Контур.Фокус", "Слот пакета", "Договор, API-ключ, клиент"],
        ],
    )
    doc.add_heading("4.1. СМЭВ — шаги", level=2)
    add_bullets(
        doc,
        [
            "Определить участника информационного взаимодействия и правовую базу видов сведений.",
            "Тестовый контур СМЭВ 3.x → промышленный; адаптер «контур ↔ шлюз».",
            "Пилот 5–10 кадастров → выключить smev_mock, включить smev_live.",
            "Ориентир только на СМЭВ: 2–6 месяцев (не блокирует этап 1).",
        ],
    )
    doc.add_heading("4.2. Битрикс24 — шаги", level=2)
    add_bullets(
        doc,
        [
            "Зафиксировать master/slave между порталом и контуром.",
            "Webhook inbound + REST outbound; маппинг стадий; правило конфликтов.",
            "Сначала одна сторона обмена, затем full_duplex после UAT журнала.",
        ],
    )

    doc.add_heading("5. Сроки первого этапа", level=1)
    add_image(
        doc,
        ASSETS / "invest-timeline-briefing.png",
        "Рисунок 3. Календарный план этапа 1 и этап интеграций",
    )
    add_table(
        doc,
        ["Недели", "Содержание", "Результат"],
        [
            ["1–2", "Инфраструктура, деплой, seed, org", "Стенд доступен"],
            ["3–4", "Роли, пилот данных, UAT, МНП", "Пилот МО + Агентство + Департамент"],
            ["5–6", "Обучение, опытная эксплуатация", "Протокол замечаний"],
            ["7–8", "Промышленный запуск, гиперкээр", "Акт ввода этапа 1"],
        ],
    )
    add_para(
        doc,
        "Итого этап 1: 6–8 недель. Буфер +2–4 недели при отсутствии сервера/споре ролей/"
        "требовании сразу СМЭВ. Этап 2+ интеграций: 2–6 месяцев параллельно или после стабилизации.",
    )

    doc.add_heading("6. Другие вероятные вопросы", level=1)
    add_bullets(
        doc,
        [
            "Стоимость: отдельно «контур этапа 1» и «интеграции по сервисам» + OPEX (хостинг, УКЭП, API, Фокус).",
            "Собственник данных — заказчик на своём контуре; вендор — по договору доступа.",
            "ПДн/КТ инвестора: минимизация полей, роли, отдельное основание для Фокуса/opendata.",
            "Этап 1 не заменяет Битрикс и публичный ЛК инвестора (INVEST-ID).",
            "Mock-выписки СМЭВ юридической силы не имеют.",
            "Недоступность МНП не останавливает учёт проектов; карта деградирует.",
            "Масштаб на все МО — волнами после пилота; узкое место — данные и обучение.",
            "Без СМЭВ в 2026 контур остаётся полезным: пакет заполняется вложениями вручную.",
            "SLA поддержки и гиперкээр 2–4 недели после запуска; именные УЗ вендора.",
            "Реестр отечественного ПО — актуальный номер записи уточнять для извещений отдельно.",
        ],
    )

    doc.add_heading("7. Решения для фиксации на встрече", level=1)
    add_bullets(
        doc,
        [
            "Утвердить границу этапа 1 без обязательных live СМЭВ/Битрикс.",
            "Назначить функционального заказчика и кураторов Департамента и Агентства.",
            "Подтвердить контур размещения и срок готовности сервера.",
            "Выбрать пилотные МО и дату опытной эксплуатации.",
            "Отдельно запустить дорожную карту интеграций с владельцами доступов.",
            "Зафиксировать приоритет: скорость запуска контура vs ожидание первой live-интеграции.",
        ],
    )

    doc.add_heading("Приложения", level=1)
    add_bullets(
        doc,
        [
            "Дизайн этапа 1: docs/superpowers/specs/2026-07-24-invest-kk-design.md",
            "Текст записки (Markdown): docs/пояснительная-записка-invest-zapusk-2026.md",
            "Деплой: docs/deploy-ubuntu-2404.md",
            "Иллюстрации: docs/word/assets/invest-*-briefing.png",
        ],
    )

    out_path = OUT / "пояснительная-записка-invest-zapusk-2026.docx"
    doc.save(out_path)
    return out_path


if __name__ == "__main__":
    path = build()
    print(path)
