"""Доски процессов ИРГИГ: опрос и обмены с ведомствами и системами."""

from __future__ import annotations

from delayu.models_irgig import (
    IrgigAgencyRequest,
    IrgigAssignment,
    IrgigChannelExchange,
    IrgigMuniPackage,
    IrgigNote,
    IrgigPzzDocument,
)

HOT = {"late", "escalated", "remarks", "rejected"}


def _mark(ok: bool) -> str:
    return "да" if ok else "нет"


def _steps(order, rows) -> list[dict]:
    counts = {code: 0 for code, _label in order}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    return [
        {"label": label, "count": counts.get(code, 0), "hot": code in HOT}
        for code, label in order
    ]


def _pzz(subsystem):
    rows = list(IrgigPzzDocument.objects.filter(subsystem=subsystem))
    return {
        "title": "Реестр ПЗЗ",
        "lead": "Первый приоритет опроса: 8 из 10 назвали отсутствие единого реестра главной пробкой. Повторно проверяется только то, что изменилось в версии.",
        "banner": "Учебный реестр. Настоящие ПЗЗ муниципалитетов сюда ещё не загружены.",
        "flow": [
            {"title": "Приём", "text": "Пакет муниципалитета попадает в реестр одной записью, а не набором файлов в почте."},
            {"title": "ФЛК и экспертиза", "text": "Повторно проверяются только изменившиеся вектор, растр и семантика."},
            {"title": "Возврат", "text": "Замечание уходит администрации текстом. Просроченный пересмотр виден без открытия карточки."},
            {"title": "РГИС", "text": "Статус публикации стоит в этой же строке. Журнал РГИС его не прячет."},
        ],
        "steps": _steps(IrgigPzzDocument.Status.choices, rows),
        "columns": ["Номер", "Муниципалитет", "Документ", "Версия", "Шаг", "Вектор", "Растр", "Семантика", "Пересмотр", "РГИС"],
        "empty_hint": "Записей нет. Следующий шаг — дождаться комплекта или завести дело, а не проверять пустую таблицу.",
        "rows": [
            {
                "tone": "warning" if row.status in HOT or "просроч" in row.review_label else "",
                "cells": [
                    row.number,
                    row.municipality,
                    row.title,
                    row.version,
                    row.get_status_display(),
                    _mark(row.vector_ok),
                    _mark(row.raster_ok),
                    _mark(row.semantics_ok),
                    row.review_label or row.note,
                    row.rgis_status or "статуса публикации нет",
                ],
            }
            for row in rows
        ],
    }


def _notes(subsystem):
    from django.urls import reverse

    from delayu.models_irgig import IrgigKrtContract

    rows = list(IrgigNote.objects.filter(subsystem=subsystem))
    numbers = {row.number: row.pk for row in IrgigKrtContract.objects.filter(subsystem=subsystem)}
    return {
        "title": "Записка и свод",
        "lead": "Записка собирается из трёх частей. В департамент она уходит только после отметки «принять текст».",
        "banner": "Учебные черновики. Текст заключения не является документом института.",
        "flow": [
            {"title": "Типовой блок", "text": "Берётся из библиотеки замечаний, не пишется заново на каждое дело."},
            {"title": "По этому делу", "text": "Факты конкретной территории: жители, школа, срок, замечание заявителю."},
            {"title": "Нормы", "text": "Подставляются отдельно. Пустое поле значит, что свод ещё нельзя закрыть."},
            {"title": "Черновик", "text": "Пока текст не принят, департамент видит заготовку, а не документ."},
        ],
        "steps": _steps(IrgigNote.Status.choices, rows),
        "empty_hint": "Записок нет. Следующий шаг — собрать черновик из типового блока, поля дела и нормы.",
        "cards": [
            {
                "title": f"{row.number} · {row.title}",
                "meta": f"{row.get_kind_display()} · {row.get_status_display()}",
                "status": "Черновик" if not row.accepted else "Текст принят",
                "tone": "" if row.accepted else "warning",
                "href": reverse("arch-contract", args=[numbers[row.number]]) + "?tab=note" if row.number in numbers else "",
                "left_label": "Типовой блок",
                "left_who": "Библиотека",
                "left_when": "",
                "left_body": row.typical or "типовой блок ещё не выбран",
                "right_label": "По этому делу",
                "right_who": "ИРГИГ",
                "right_when": "",
                "right_body": row.individual or "фактов дела ещё нет",
                "next": row.norms or "Нормы ещё не подставлены. Следующий шаг — дописать нормы и только потом принимать текст.",
            }
            for row in rows
        ],
    }


def _assignments(subsystem):
    rows = list(IrgigAssignment.objects.filter(subsystem=subsystem))
    return {
        "title": "Поручения",
        "lead": "Лёгкий контур вместо почты и мессенджеров: входящее, поручение, срок, исполнение. Третий приоритет опроса.",
        "banner": "Учебные поручения, не журнал канцелярии.",
        "flow": [
            {"title": "Входящее", "text": "Поручение появляется из департамента, администрации или отдела, без письма в мессенджере."},
            {"title": "Срок", "text": "У поручения есть срок. Просроченное горит у той роли, которая его ведёт."},
            {"title": "Исполнение", "text": "Шаг виден в списке: в работе, просрочено или исполнено."},
        ],
        "steps": _steps(IrgigAssignment.Status.choices, rows),
        "columns": ["Номер", "Тема", "Откуда", "Срок", "Шаг", "Кто ведёт"],
        "empty_hint": "Записей нет. Следующий шаг — дождаться комплекта или завести дело, а не проверять пустую таблицу.",
        "rows": [
            {
                "tone": "danger" if row.status == "late" else "",
                "cells": [row.number, row.title, row.source, row.due_label, row.get_status_display(), row.owner],
            }
            for row in rows
        ],
    }


def _agencies(subsystem):
    from delayu.services.irgig_work import present_agency

    rows = list(IrgigAgencyRequest.objects.filter(subsystem=subsystem))
    return {
        "title": "Краевые ведомства и отделы ДАГ",
        "lead": "Институт спрашивает, ведомство отвечает позицией, позиция входит в свод. Отдел ДАГ — 10 дней, краевое ведомство — 30.",
        "banner": "Учебный контур. Запрос фиксируется в карточке и в ведомство не уходит: канал не подключён.",
        "flow": [
            {"title": "Вопрос из дела", "text": "ИРГИГ формулирует, какая позиция нужна для свода. Имя сотрудника не подставляется."},
            {"title": "Запрос", "text": "Отдел департамента отвечает за 10 дней, краевое ведомство — за 30. Дата запроса запускает часы."},
            {"title": "Ответ", "text": "Позиция пишется в правую колонку карточки. Пока её нет, этот вопрос в своде открыт."},
            {"title": "Эскалация", "text": "Срок вышел и ответа нет — карточка сама становится эскалацией и попадает департаменту в «Сегодня»."},
        ],
        "steps": _steps(IrgigAgencyRequest.Status.choices, rows),
        "empty_hint": "Запросов нет. Следующий шаг — зафиксировать вопрос отделу ДАГ или краевому ведомству.",
        "cards": [present_agency(row) for row in rows],
    }


def _muni(subsystem):
    from delayu.services.irgig_work import checklist_gaps, municipality_letter

    rows = list(IrgigMuniPackage.objects.filter(subsystem=subsystem))
    cards = []
    for row in rows:
        gaps = checklist_gaps(row)
        cards.append({
            "title": f"{row.municipality} · {row.subject}",
            "meta": f"{row.kind} · дело {row.case_number or 'не привязано'}",
            "status": row.get_status_display(),
            "tone": "warning" if row.status == "remarks" else ("success" if row.status == "accepted" else ""),
            "href": "",
            "left_label": "Что прислал муниципалитет",
            "left_who": row.municipality,
            "left_when": "",
            "left_body": row.completeness or "комплект не описан",
            "right_label": "Ответ института",
            "right_who": "ИРГИГ",
            "right_when": "",
            "right_body": municipality_letter(row),
            "next": "Приём закрыт: " + "; ".join(gaps) if gaps else "Комплект можно принимать. Кабинет муниципалитета ещё не подключён, текст ответа собирается здесь.",
        })
    return {
        "title": "Муниципалитеты",
        "lead": "Пакет приходит в одно окно. Институт отвечает текстом замечаний, а не письмом по почте.",
        "banner": "Учебные пакеты. Кабинет муниципалитета к этому контуру ещё не подключён.",
        "flow": [
            {"title": "Пакет", "text": "Администрация кладёт комплект в одно окно: заявление, ПЗЗ или концепцию."},
            {"title": "Проверка", "text": "Смотрят только то, что изменилось: вектор, растр, семантику и таблицу атрибутов."},
            {"title": "Ответ", "text": "Замечание собирается в текст. Муниципалитет видит статус в этой карточке."},
            {"title": "Приём", "text": "Без полного комплекта статус «принято» не ставится."},
        ],
        "steps": _steps(IrgigMuniPackage.Status.choices, rows),
        "empty_hint": "Пакетов нет. Следующий шаг — дождаться комплекта муниципалитета в этом окне.",
        "cards": cards,
    }


def _channel(subsystem, channel, title, lead, banner, flow):
    rows = list(IrgigChannelExchange.objects.filter(subsystem=subsystem, channel=channel))
    return {
        "title": title,
        "lead": lead,
        "banner": banner,
        "flow": flow,
        "steps": _steps(IrgigChannelExchange.Status.choices, rows),
        "empty_hint": "Фактов нет. Следующий шаг — завести черновик обмена, без живой отправки.",
        "cards": [
            {
                "title": f"{row.related or 'без дела'} · {row.subject}",
                "meta": row.system_name,
                "status": row.get_status_display(),
                "tone": "danger" if row.status == "rejected" else ("success" if row.status == "received" else ""),
                "href": "",
                "left_label": "Запрос",
                "left_who": "ИРГИГ",
                "left_when": "",
                "left_body": row.request_note or "текст запроса ещё не записан",
                "right_label": "Ответ",
                "right_who": row.system_name,
                "right_when": "",
                "right_body": row.response_note or "Ответа нет. Канал не подключён, отправка отсюда не выполняется.",
                "next": "Это журнал факта. Кнопка отправки появится, когда канал подключат.",
            }
            for row in rows
        ],
    }


def board(subsystem, code: str) -> dict:
    if code == "agencies":
        from delayu.services.irgig_work import auto_escalate

        auto_escalate(subsystem)
    if code == "pzz":
        return _pzz(subsystem)
    if code == "notes":
        return _notes(subsystem)
    if code == "assignments":
        return _assignments(subsystem)
    if code == "agencies":
        return _agencies(subsystem)
    if code == "muni":
        return _muni(subsystem)
    if code == "smev":
        return _channel(
            subsystem,
            IrgigChannelExchange.Channel.SMEV,
            "СМЭВ",
            "Федеральный обмен: вид сведений, запрос, ответ, перенос факта в карточку. Сейчас в журнале ЕГРН и ЕГРЮЛ.",
            "Канал СМЭВ не подключён. Записи учебные, запросы в федеральные системы не уходят.",
            [
                {"title": "Вид сведений", "text": "В карточке фиксируется, что именно нужно: выписка ЕГРН или сведения ЕГРЮЛ."},
                {"title": "Запрос", "text": "Текст запроса лежит слева. В СМЭВ он не уходит."},
                {"title": "Ответ", "text": "Справа — учебный ответ или пусто, если ответа ещё нет."},
                {"title": "Факт в деле", "text": "Ответ переносится в карточку договора и не становится новым реестром."},
            ],
        )
    if code == "rgis":
        return _channel(
            subsystem,
            IrgigChannelExchange.Channel.RGIS,
            "РГИС",
            "Пакет слоя проходит проверку и публикуется в региональной ГИС. Отказ возвращает пакет в карточку ПЗЗ.",
            "Контур РГИС не подключён. Журнал показывает учебный маршрут публикации.",
            [
                {"title": "Пакет слоя", "text": "Институт собирает вектор, растр или семантику, которые изменились."},
                {"title": "На публикацию", "text": "Пакет отмечается как отправленный. В РГИС он отсюда не уходит."},
                {"title": "Возврат", "text": "Причина возврата пишется справа и возвращает пакет в карточку ПЗЗ."},
                {"title": "Статус на ПЗЗ", "text": "Тот же статус виден в реестре ПЗЗ, не только в этом журнале."},
            ],
        )
    if code == "gisogd":
        return _channel(
            subsystem,
            IrgigChannelExchange.Channel.GISOGD,
            "ГИСОГД Краснодарского края",
            "Отдельный контур размещения: единая форма загрузки, проверка по требованиям департамента, статус в ГИСОГД края.",
            "ГИСОГД края не подключена. Размещение документов отсюда не выполняется.",
            [
                {"title": "Документ", "text": "В карточке указано, что размещаем: ПЗЗ или ДПТ, и к какому делу это относится."},
                {"title": "Очередь", "text": "Статус «отправлено» значит, что документ стоит в очереди. Кнопки размещения нет."},
                {"title": "Возврат", "text": "Причина возврата — справа. Контур в ГИСОГД из-за замечания НСПД не переписывается."},
                {"title": "Размещён", "text": "Ответ «размещён» закрывает факт. Это не копия реестра ГИСОГД."},
            ],
        )
    raise KeyError(code)


def desk_cards(subsystem) -> list[dict]:
    exchange = IrgigChannelExchange.objects.filter(subsystem=subsystem)
    return [
        {"url": "arch-pzz", "label": "Реестр ПЗЗ", "count": IrgigPzzDocument.objects.filter(subsystem=subsystem).count(), "hint": "8 из 10: нет единого реестра"},
        {"url": "arch-notes", "label": "Записка и свод", "count": IrgigNote.objects.filter(subsystem=subsystem).count(), "hint": "половина времени — на тексты"},
        {"url": "arch-assignments", "label": "Поручения", "count": IrgigAssignment.objects.filter(subsystem=subsystem).count(), "hint": "вместо почты и мессенджеров"},
        {"url": "arch-agencies", "label": "Ведомства края", "count": IrgigAgencyRequest.objects.filter(subsystem=subsystem).count(), "hint": "ДАГ и краевые ведомства, 10 и 30 дней"},
        {"url": "arch-muni", "label": "Муниципалитеты", "count": IrgigMuniPackage.objects.filter(subsystem=subsystem).count(), "hint": "6 из 10 работают с администрациями"},
        {"url": "arch-smev", "label": "СМЭВ", "count": exchange.filter(channel="smev").count(), "hint": "ЕГРН и ЕГРЮЛ, канал не подключён"},
        {"url": "arch-rgis", "label": "РГИС", "count": exchange.filter(channel="rgis").count(), "hint": "публикация слоёв"},
        {"url": "arch-gisogd", "label": "ГИСОГД края", "count": exchange.filter(channel="gisogd").count(), "hint": "отдельное размещение документов"},
    ]
