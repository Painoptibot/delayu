"""Печатные формы контура «АИС Имущество»: встроенные шаблоны Word и их хранение в PrintTemplate.

Встроенные шаблоны — рабочие заготовки. Формы заказчика загружаются поверх них
в PrintTemplate с тем же кодом и сразу используются генератором.
"""

from __future__ import annotations

import io
from contextlib import contextmanager
from contextvars import ContextVar

from django.core.files.base import ContentFile

from delayu.models import PrintTemplate
from delayu.services.docx_render import render_docx

_TRIAL: ContextVar[dict | None] = ContextVar("property_template_trial", default=None)

ORG_TITLE = (
    "Департамент муниципальной собственности и городских земель "
    "администрации муниципального образования город Краснодар"
)


def _doc(blocks: list) -> bytes:
    """blocks: строки (абзацы), ("b", текст) — жирный по центру, ("table", [заголовки], [метки строки], for)."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)
    for block in blocks:
        if isinstance(block, str):
            doc.add_paragraph(block)
        elif block[0] == "b":
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.add_run(block[1]).bold = True
        elif block[0] == "c":
            p = doc.add_paragraph(block[1])
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif block[0] == "table":
            _, headers, cells, loop = block
            table = doc.add_table(rows=1 if headers else 0, cols=len(cells))
            table.style = "Table Grid"
            if headers:
                for cell, text in zip(table.rows[0].cells, headers, strict=True):
                    cell.text = text
                    cell.paragraphs[0].runs[0].bold = True
            row = table.add_row().cells
            for i, text in enumerate(cells):
                row[i].text = (loop if i == 0 else "") + text
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _extract():
    return _doc([
        ("c", ORG_TITLE),
        ("b", "ВЫПИСКА № {{ number }}"),
        ("c", "из реестра муниципального имущества муниципального образования город Краснодар"),
        "Сведения по состоянию на {{ on_date }}. Дата выдачи {{ issued }}.",
        "{% if recipient %}",
        "Выдана: {{ recipient }}.",
        "{% endif %}",
        "{% if purpose %}",
        "Цель запроса: {{ purpose }}.",
        "{% endif %}",
        ("table", None, ["{{ r.label }}", "{{ r.value }}"], "{% for r in rows %}"),
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _prev_decision():
    return _doc([
        ("b", "ПРОЕКТ РЕШЕНИЯ"),
        ("c", "о выявлении правообладателя ранее учтённого объекта недвижимости"),
        "г. Краснодар                                                                                  {{ today }}",
        (
            "В соответствии со статьёй 69.1 Федерального закона от 13.07.2015 № 218-ФЗ «О государственной "
            "регистрации недвижимости» выявлено:"
        ),
        (
            "1. В отношении {{ case.object_kind_label }} с кадастровым номером {{ case.cadastral_number }}, "
            "расположенного по адресу: {{ case.address }}{% if case.area %}, площадью {{ case.area }} кв. м{% endif %}, "
            "в качестве его правообладателя, владеющего данным объектом на праве {{ case.right_kind }}, "
            "выявлен(о): {{ candidate.name }}{% if candidate.inn %}, ИНН {{ candidate.inn }}{% endif %}"
            "{% if candidate.address %}, адрес: {{ candidate.address }}{% endif %}."
        ),
        "2. Право подтверждается: {{ case.right_document }}.",
        (
            "3. Лицо, выявленное в качестве правообладателя, либо иные заинтересованные лица вправе представить "
            "возражения относительно сведений о правообладателе в течение сорока пяти дней со дня получения "
            "проекта решения."
        ),
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _prev_notice():
    return _doc([
        "{{ candidate.name }}",
        "{{ candidate.address }}",
        "",
        ("b", "Уведомление"),
        (
            "Администрация муниципального образования город Краснодар сообщает, что подготовлен проект решения "
            "о выявлении Вас в качестве правообладателя ранее учтённого объекта недвижимости с кадастровым номером "
            "{{ case.cadastral_number }} ({{ case.address }}). Проект решения прилагается."
        ),
        (
            "Возражения относительно сведений, указанных в проекте решения, могут быть представлены "
            "до {{ case.objection_deadline }} в департамент муниципальной собственности и городских земель."
        ),
        "Дело № {{ case.number }}.",
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _prev_rosreestr():
    return _doc([
        "Межмуниципальный отдел Управления Росреестра по Краснодарскому краю",
        "",
        ("b", "О направлении решения о выявлении правообладателя"),
        (
            "Направляем решение от {{ case.decision_date }} № {{ case.decision_number }} о выявлении правообладателя "
            "ранее учтённого объекта недвижимости с кадастровым номером {{ case.cadastral_number }} для внесения "
            "сведений в Единый государственный реестр недвижимости."
        ),
        "Правообладатель: {{ candidate.name }}{% if candidate.inn %}, ИНН {{ candidate.inn }}{% endif %}.",
        "Дело № {{ case.number }}.",
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _prev_inspection():
    return _doc([
        ("b", "АКТ ОСМОТРА"),
        ("c", "здания, сооружения или объекта незавершённого строительства"),
        "Дата осмотра: {{ case.inspection_act_date }}.",
        "Объект: {{ case.object_kind_label }}, кадастровый номер {{ case.cadastral_number }}, адрес: {{ case.address }}.",
        "При осмотре установлено, что объект прекратил существование.",
        "",
        "Члены комиссии: ______________________",
    ])


def _prev_summary():
    return _doc([
        ("b", "Сводный отчёт о выявлении правообладателей ранее учтённых объектов"),
        "По состоянию на {{ today }}. Всего дел: {{ total }}.",
        ("table", ["Этап", "Дел"], ["{{ s.label }}", "{{ s.count }}"], "{% for s in stages %}"),
        "",
        ("table", ["Результат", "Дел"], ["{{ r.label }}", "{{ r.count }}"], "{% for r in results %}"),
    ])


def _reconciliation():
    return _doc([
        ("b", "АКТ СВЕРКИ ВЗАИМНЫХ РАСЧЁТОВ"),
        ("c", "за период с {{ start }} по {{ end }}"),
        ("c", "по договору {{ contract.number }} от {{ contract.signed_at }} ({{ contract.kind }})"),
        "Стороны: {{ lessor }} и {{ tenant }}{% if tenant_inn %}, ИНН {{ tenant_inn }}{% endif %}.",
        "Сальдо на {{ start }}: основной долг {{ opening.debt|money }} руб., пени {{ opening.penalty|money }} руб.",
        ("table", ["Дата", "Операция", "Начислено", "Оплачено"],
         ["{{ r.date }}", "{{ r.text }}", "{{ r.accrued }}", "{{ r.paid }}"], "{% for r in rows %}"),
        "Обороты за период: начислено {{ totals.accrued|money }} руб., оплачено {{ totals.paid|money }} руб.",
        (
            "Сальдо на {{ end }}: основной долг {{ closing.debt|money }} руб., пени {{ closing.penalty|money }} руб. "
            "{% if closing.total_positive %}Задолженность {{ tenant }} перед {{ lessor }} составляет "
            "{{ closing.total|money }} руб.{% endif %}"
        ),
        "",
        "От {{ lessor }}: {{ signer_position }} ______________ / {{ signer_name }} /",
        "От {{ tenant }}: ______________ / ______________ /",
    ])


def _claim():
    return _doc([
        "{{ tenant.name }}",
        "{% if tenant.inn %}",
        "ИНН {{ tenant.inn }}",
        "{% endif %}",
        "{{ tenant.address }}",
        "",
        ("c", ORG_TITLE),
        "Исх. № {{ number }} от {{ date }}",
        ("b", "ПРЕТЕНЗИЯ"),
        ("c", "о погашении задолженности по договору № {{ contract.number }} от {{ contract.signed_at }}"),
        (
            "Между департаментом муниципальной собственности и городских земель администрации муниципального образования "
            "город Краснодар и {{ tenant.name }} заключён договор № {{ contract.number }} от {{ contract.signed_at }} "
            "({{ contract.kind }}). Обязательства по внесению платы исполняются ненадлежащим образом"
            "{% if overdue_since %}: просрочка с {{ overdue_since }}{% endif %}."
        ),
        "По состоянию на {{ on_date }} задолженность составляет {{ total }} руб., в том числе:",
        "основной долг — {{ debt }} руб.;",
        "пени — {{ penalty }} руб.",
        ("table", ["Период", "Срок оплаты", "Не оплачено, руб."], ["{{ r.period }}", "{{ r.due }}", "{{ r.rest }}"],
         "{% for r in unpaid %}"),
        (
            "На основании статей 309, 310, 330, 614 Гражданского кодекса Российской Федерации и условий договора "
            "предлагаем в срок {{ due_days }} календарных дней с даты получения претензии, но не позднее {{ due_date }}, "
            "погасить задолженность и пени по реквизитам, указанным в договоре."
        ),
        (
            "В случае неисполнения требования департамент обратится в суд с иском о взыскании задолженности, пени "
            "по день фактической оплаты и судебных расходов."
        ),
        "Приложение: расчёт задолженности и пени.",
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
        "",
        ("b", "Расчёт пени"),
        ("table", ["Период долга", "Долг", "С", "По", "Дней", "Ставка в день", "Пени"],
         ["{{ p.period }}", "{{ p.debt }}", "{{ p.from }}", "{{ p.to }}", "{{ p.days }}", "{{ p.rate }}", "{{ p.amount }}"],
         "{% for p in penalty_rows %}"),
    ])


def _lawsuit():
    return _doc([
        "В {{ court_name }}",
        "",
        ("Истец: департамент муниципальной собственности и городских земель администрации муниципального образования "
        "город Краснодар"),
        ("Ответчик: {{ defendant.name }}{% if defendant.inn %}, ИНН {{ defendant.inn }}{% endif %}"
        "{% if defendant.ogrn %}, ОГРН {{ defendant.ogrn }}{% endif %}, адрес: {{ defendant.legal_address }}"),
        "Цена иска: {{ price }} руб.",
        "{% if duty_exempt %}",
        ("Государственная пошлина: истец освобождён (подп. 1.1 п. 1 ст. 333.37 НК РФ); размер — {{ duty }} руб. "
        "({{ duty_text }})."),
        "{% endif %}",
        "{% if not duty_exempt %}",
        "Государственная пошлина: {{ duty }} руб. ({{ duty_text }}).",
        "{% endif %}",
        ("b", "ИСКОВОЕ ЗАЯВЛЕНИЕ"),
        ("c", "о взыскании задолженности и пени по договору № {{ contract.number }} от {{ contract.signed_at }}"),
        (
            "Между истцом и ответчиком заключён договор № {{ contract.number }} от {{ contract.signed_at }} "
            "({{ contract.kind }}). Ответчик обязательства по внесению платы не исполнил. По состоянию на {{ on_date }} "
            "основной долг составляет {{ debt }} руб., пени — {{ penalty }} руб."
        ),
        "{% if claim %}",
        (
            "Претензионный порядок соблюдён: претензия № {{ claim.number }} от {{ claim.date }}"
            "{% if claim.sent_at %} направлена {{ claim.sent_at }}{% endif %}; требования не исполнены."
        ),
        "{% endif %}",
        (
            "На основании статей 309, 310, 330, 614 Гражданского кодекса Российской Федерации, статей 4, 125, 126 "
            "Арбитражного процессуального кодекса Российской Федерации (статей 131, 132 Гражданского процессуального "
            "кодекса Российской Федерации) прошу:"
        ),
        "1. Взыскать с ответчика основной долг в размере {{ debt }} руб.",
        "2. Взыскать с ответчика пени в размере {{ penalty }} руб. по состоянию на {{ on_date }}.",
        "{% if penalty_until_paid %}",
        ("3. Взыскать с ответчика пени, начисленные на сумму долга с даты, следующей за {{ on_date }}, по день "
        "фактической оплаты долга."),
        "{% endif %}",
        "Порядок рассмотрения: {{ procedure }}.",
        "",
        ("Приложения: расчёт задолженности и пени; копия договора; копия претензии и доказательства её направления; "
        "выписка из ЕГРЮЛ (ЕГРИП) в отношении ответчика; доказательства направления копии иска ответчику."),
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
        "{{ today }}",
        "",
        ("b", "Расчёт задолженности"),
        ("table", ["Период", "Срок оплаты", "Не оплачено, руб."], ["{{ r.period }}", "{{ r.due }}", "{{ r.rest }}"],
         "{% for r in unpaid %}"),
        ("b", "Расчёт пени"),
        ("table", ["Период долга", "Долг", "С", "По", "Дней", "Ставка в день", "Пени"],
         ["{{ p.period }}", "{{ p.debt }}", "{{ p.from }}", "{{ p.to }}", "{{ p.days }}", "{{ p.rate }}", "{{ p.amount }}"],
         "{% for p in penalty_rows %}"),
    ])


def _rent_notice():
    return _doc([
        "{{ tenant.name }}",
        "{% if tenant.inn %}",
        "ИНН {{ tenant.inn }}",
        "{% endif %}",
        "{{ tenant.address }}",
        "",
        ("c", ORG_TITLE),
        "Исх. № ____________ от {{ today }}",
        ("b", "УВЕДОМЛЕНИЕ"),
        ("c", "об изменении размера платы по договору № {{ contract.number }} от {{ contract.signed_at }}"),
        (
            "Сообщаем, что с {{ effective_from }} размер платы по договору № {{ contract.number }} "
            "от {{ contract.signed_at }} ({{ contract.kind }}) изменяется{% if reason %}: {{ reason }}{% endif %}."
        ),
        ("table", ["Вид платы", "Было, руб. в год", "Стало, руб. в год", "Изменение, руб."],
         ["{{ r.kind }}", "{{ r.old|money }}", "{{ r.new|money }}", "{{ r.delta|money }}"], "{% for r in rows %}"),
        "Итого годовой размер платы с {{ effective_from }}: {{ total_new|money }} руб.",
        (
            "Изменение размера платы не требует заключения дополнительного соглашения, если это предусмотрено "
            "условиями договора. Плату вносить по прежним реквизитам с указанием номера договора."
        ),
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _payment_query():
    return _doc([
        "{{ payment.payer_name }}",
        "{% if payment.payer_inn %}",
        "ИНН {{ payment.payer_inn }}",
        "{% endif %}",
        "",
        ("c", ORG_TITLE),
        "Исх. № ____________ от {{ today }}",
        ("b", "ЗАПРОС"),
        ("c", "о выявлении принадлежности платежа"),
        (
            "В адрес департамента поступил платёж, принадлежность которого не удаётся установить по реквизитам "
            "платёжного документа:"
        ),
        ("table", None, ["{{ r.label }}", "{{ r.value }}"], "{% for r in rows %}"),
        (
            "Просим в течение 10 рабочих дней сообщить номер договора (иного основания), в счёт которого внесён платёж, "
            "вид платежа (основной долг, пени) и период, а также при необходимости направить письмо об уточнении "
            "платежа. До получения ответа платёж учитывается как невыясненное поступление."
        ),
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _refund_request():
    return _doc([
        ("c", ORG_TITLE),
        ("b", "ЗАЯВКА НА ВОЗВРАТ № {{ refund.number }} от {{ refund.date }}"),
        ("c", "излишне (ошибочно) уплаченных платежей"),
        "Администратор доходов: {{ payee.name }}, ИНН {{ payee.inn }}, КПП {{ payee.kpp }}.",
        ("table", None, ["{{ r.label }}", "{{ r.value }}"], "{% for r in rows %}"),
        "Основание возврата: {{ refund.reason }}.",
        "",
        "Руководитель ______________________ / ______________ /",
        "Главный бухгалтер ______________________ / ______________ /",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _payment_order():
    return _doc([
        ("b", "ПЛАТЁЖНОЕ ПОРУЧЕНИЕ № {{ refund.number }}"),
        "Дата: {{ refund.date }}. Вид платежа: электронно. Сумма: {{ refund.amount|money }} руб. ({{ amount_text }}).",
        ("table", ["Реквизит", "Значение"], ["{{ r.label }}", "{{ r.value }}"], "{% for r in rows %}"),
        "Назначение платежа: {{ purpose }}",
        "",
        "Подписи: ______________________ / ______________________",
        "Отметки банка: ______________________",
    ])


def _decision_act():
    return _doc([
        ("c", "АДМИНИСТРАЦИЯ МУНИЦИПАЛЬНОГО ОБРАЗОВАНИЯ ГОРОД КРАСНОДАР"),
        ("b", "{{ decision.act_kind }}"),
        ("c", "от {{ decision.act_date_text }}" + " " * 40 + "№ {{ decision.act_number }}"),
        ("b", "{{ decision.title }}"),
        (
            "В соответствии с Гражданским кодексом Российской Федерации, Федеральным законом от 06.10.2003 № 131-ФЗ "
            "«Об общих принципах организации местного самоуправления в Российской Федерации»"
            "{% if applicant %}, на основании обращения {{ applicant }}{% endif %}"
            "{% if decision.notes %}, {{ decision.notes }}{% endif %}:"
        ),
        "1. {{ decision.kind }}{% if recipient.name %} — {{ recipient.text }}{% endif %} в отношении имущества согласно перечню:",
        ("table", ["№", "Реестровый номер", "Наименование", "Адрес", "Кадастровый номер", "Площадь, кв. м"],
         ["{{ i.n }}", "{{ i.reg_number }}", "{{ i.name }}{% if i.new_value %} — {{ i.new_value }}{% endif %}",
          "{{ i.address }}", "{{ i.cadastral_number }}", "{{ i.area }}"], "{% for i in items %}"),
        "2. Департаменту муниципальной собственности и городских земель внести изменения в реестр муниципального имущества.",
        "3. Контроль за выполнением возложить на директора департамента муниципальной собственности и городских земель.",
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
        "Проект № {{ decision.number }}",
    ])


def _auction_notice():
    return _doc([
        ("c", ORG_TITLE),
        ("b", "ИЗВЕЩЕНИЕ № {{ auction.number }}"),
        ("c", "о проведении торгов: {{ auction.purpose }} ({{ auction.form }}{% if auction.electronic %}, в электронной форме{% endif %})"),
        "{{ auction.title }}",
        "Номер извещения на torgi.gov.ru: {{ auction.notice_number }}.{% if auction.electronic %} Электронная площадка: {{ auction.platform }}.{% endif %}",
        "Приём заявок: с {{ auction.applications_from }} по {{ auction.applications_to }}. Дата проведения торгов: {{ auction.auction_date }}.",
        ("table", ["Лот", "Объект", "Адрес", "Кадастровый номер", "Площадь", "Начальная цена, руб.", "Шаг, %", "Задаток, руб.", "Срок, лет"],
         ["{{ l.number }}", "{{ l.name }}", "{{ l.address }}", "{{ l.cadastral_number }}", "{{ l.area }}", "{{ l.start_price|money }}",
          "{{ l.step }}", "{{ l.deposit|money }}", "{{ l.lease_years }}"], "{% for l in lots %}"),
        (
            "Задаток вносится до окончания срока приёма заявок. Заявитель, не допущенный к участию, участники, "
            "не ставшие победителями, получают задаток в течение пяти рабочих дней со дня подписания протокола. "
            "Задаток победителя засчитывается в оплату по договору."
        ),
        "{% if auction.notes %}{{ auction.notes }}{% endif %}",
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _auction_protocol():
    return _doc([
        ("c", ORG_TITLE),
        ("b", "ПРОТОКОЛ"),
        ("c", "об итогах торгов № {{ auction.number }} ({{ auction.form }})"),
        "{{ auction.title }}. Извещение № {{ auction.notice_number }} от {{ auction.publish_date }}. Дата торгов: {{ auction.auction_date }}.",
        ("table", ["Лот", "Объект", "Начальная цена, руб.", "Участники", "Победитель", "Цена, руб.", "Итог"],
         ["{{ l.number }}", "{{ l.name }}, {{ l.address }}", "{{ l.start_price|money }}", "{{ l.participants }}", "{{ l.winner }}",
          "{{ l.final_price }}", "{{ l.status }}{% if l.fail_reason %}: {{ l.fail_reason }}{% endif %}"], "{% for l in lots %}"),
        "Отказано в допуске: {{ rejected_text }}.",
        "",
        "Председатель комиссии ______________________",
        "Члены комиссии ______________________",
    ])


def _preemptive_offer():
    return _doc([
        "{{ buyer.name }}",
        "{{ buyer.address }}",
        ("c", ORG_TITLE),
        ("b", "ПРЕДЛОЖЕНИЕ"),
        ("c", "о заключении договора купли-продажи арендуемого имущества (Федеральный закон от 22.07.2008 № 159-ФЗ)"),
        (
            "Уведомляем о реализации Вами преимущественного права на приобретение арендуемого имущества: "
            "{{ item.name }}, {{ item.address }}{% if item.cadastral_number %}, кадастровый номер {{ item.cadastral_number }}{% endif %}"
            "{% if item.area %}, площадь {{ item.area }} кв. м{% endif %}, реестровый номер {{ item.reg_number }}."
        ),
        "Цена продажи по отчёту об оценке рыночной стоимости: {{ item.price|money }} руб.",
        "{% if item.installment_years %}Оплата в рассрочку на {{ item.installment_years }} лет с начислением процентов на неоплаченную сумму исходя из ключевой ставки Банка России.{% endif %}",
        (
            "Предложение может быть принято в течение тридцати дней со дня его получения{% if item.deadline %} "
            "(до {{ item.deadline }}){% endif %}. При непринятии предложения или пропуске срока преимущественное право утрачивается."
        ),
        "Проект договора купли-продажи прилагается.",
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _privatization_report():
    return _doc([
        ("c", ORG_TITLE),
        ("b", "ОТЧЁТ"),
        ("c", "о результатах приватизации муниципального имущества: {{ plan.title }}"),
        "План утверждён: {{ plan.approval }}. Сведения на {{ today }}.",
        ("table", ["№", "Реестровый номер", "Объект", "Способ", "Срок", "Ориентировочная цена", "Статус", "Цена продажи", "Дата"],
         ["{{ r.n }}", "{{ r.reg_number }}", "{{ r.name }}, {{ r.address }}", "{{ r.method }}", "{{ r.term }}", "{{ r.expected }}",
          "{{ r.status }}", "{{ r.price }}", "{{ r.date }}"], "{% for r in rows %}"),
        "Объектов в плане: {{ total }}; приватизировано: {{ sold }}; поступления: {{ income|money }} руб. (прогноз {{ expected|money }} руб.).",
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _control_act():
    return _doc([
        ("c", ORG_TITLE),
        ("b", "АКТ № {{ event.act_number }}"),
        ("c", "{{ event.scope }}: {{ event.kind }}"),
        "Дата составления: {{ event.act_date }}. Учётный номер в ЕРКНМ: {{ event.erknm }}.",
        "Основание: {{ event.basis }}. Срок проведения: с {{ event.date_from }} по {{ event.date_to }}.",
        "Объект: {{ event.object }} — кадастровый номер {{ event.cadastral_number }}, адрес: {{ event.address }}.",
        "Контролируемое лицо: {{ subject.name }}{% if subject.inn %}, ИНН {{ subject.inn }}{% endif %}.",
        "Установлено: {{ event.findings }}",
        "Результат: {{ event.result }}.",
        ("table", ["№", "Нарушение", "Описание", "Площадь, кв. м"],
         ["{{ v.n }}", "{{ v.kind }}", "{{ v.description }}", "{{ v.area }}"], "{% for v in violations %}"),
        "",
        "Должностное лицо: {{ event.inspector }} ______________________",
        "С актом ознакомлен(а): ______________________",
    ])


def _control_prescription():
    return _doc([
        "{{ subject.name }}",
        ("c", ORG_TITLE),
        ("b", "ПРЕДПИСАНИЕ № {{ prescription.number }}"),
        ("c", "об устранении выявленных нарушений от {{ prescription.date }}"),
        (
            "По результатам мероприятия «{{ event.kind }}» (акт № {{ event.act_number }} от {{ event.act_date }}) в отношении объекта "
            "{{ event.address }} (кадастровый номер {{ event.cadastral_number }}) выявлены нарушения. Предписывается устранить их в срок:"
        ),
        ("table", ["№", "Нарушение", "Описание", "Срок устранения"],
         ["{{ v.n }}", "{{ v.kind }}", "{{ v.description }}", "{{ v.deadline }}"], "{% for v in violations %}"),
        "О выполнении предписания сообщить в департамент до истечения срока с приложением подтверждающих документов.",
        "Неисполнение предписания в срок влечёт ответственность по статье 19.5 КоАП РФ.",
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
    ])


def _appeal_answer():
    return _doc([
        "{{ applicant.name }}",
        "{{ applicant.address }}",
        ("c", ORG_TITLE),
        ("c", "Ответ на обращение № {{ appeal.number }} от {{ appeal.received_at }}"),
        "{% if appeal.epgu_number %}Заявление ЕПГУ № {{ appeal.epgu_number }}.{% endif %}",
        "Предмет обращения: {{ appeal.kind|lower }}. {{ appeal.summary }}",
        "{{ appeal.answer }}",
        "{% if appeal.extract %}Выписка из реестра муниципального имущества № {{ appeal.extract }} прилагается.{% endif %}",
        (
            "{% if appeal.refused %}Решение об отказе может быть обжаловано в досудебном порядке "
            "либо в суде в установленный законом срок.{% endif %}"
        ),
        "",
        "{{ signer_position }} ______________________ / {{ signer_name }} /",
        "Дата: {{ appeal.answered_at }}",
    ])


BUILTIN = {
    "property_extract": ("Выписка из реестра муниципального имущества", _extract),
    "property_payment_query": ("Платежи: запрос на выявление принадлежности платежа", _payment_query),
    "property_refund_request": ("Платежи: заявка на возврат", _refund_request),
    "property_payment_order": ("Платежи: платёжное поручение на возврат", _payment_order),
    "property_reconciliation": ("Договоры: акт сверки взаимных расчётов", _reconciliation),
    "property_rent_notice": ("Договоры: уведомление об изменении размера платы", _rent_notice),
    "property_claim": ("Претензии: претензия о погашении задолженности", _claim),
    "property_lawsuit": ("Претензии: исковое заявление о взыскании задолженности", _lawsuit),
    "prev518_decision": ("518-ФЗ: проект решения о выявлении правообладателя", _prev_decision),
    "prev518_notice": ("518-ФЗ: уведомление лица о проекте решения", _prev_notice),
    "prev518_rosreestr": ("518-ФЗ: сопроводительное письмо в Росреестр", _prev_rosreestr),
    "prev518_inspection": ("518-ФЗ: акт осмотра объекта", _prev_inspection),
    "prev518_summary": ("518-ФЗ: сводный отчёт", _prev_summary),
    "decision_act": ("Решения: проект распоряжения (постановления)", _decision_act),
    "auction_notice": ("Торги: извещение о проведении торгов", _auction_notice),
    "auction_protocol": ("Торги: протокол об итогах", _auction_protocol),
    "preemptive_offer": ("Приватизация: предложение арендатору (159-ФЗ)", _preemptive_offer),
    "privatization_report": ("Приватизация: отчёт о результатах", _privatization_report),
    "control_act": ("Контроль: акт контрольного мероприятия", _control_act),
    "control_prescription": ("Контроль: предписание об устранении нарушений", _control_prescription),
    "appeal_answer": ("Обращения: ответ заявителю", _appeal_answer),
}

DEFAULT_SIGNER = {"signer_position": "Должностное лицо", "signer_name": "______________"}


def _ensure_columns():
    from delayu.services.uzhv_documents import ensure_print_template_columns

    ensure_print_template_columns()


def ensure_property_templates(subsystem) -> int:
    """Создаёт печатные формы контура, которых ещё нет; существующие (в т.ч. загруженные заказчиком) не трогает."""
    _ensure_columns()
    created = 0
    for code, (name, builder) in BUILTIN.items():
        tpl, was_created = PrintTemplate.objects.get_or_create(
            subsystem=subsystem, code=code,
            defaults={"name": name, "body": "Шаблон Word: см. файл.", "output_format": "docx"},
        )
        if was_created or not tpl.template_file:
            tpl.template_file.save(f"{subsystem.code}_{code}.docx", ContentFile(builder()), save=True)
            created += int(was_created)
    return created


@contextmanager
def trial(code: str, content: bytes | None = None):
    """Подменяет шаблон на время пробного формирования и запоминает переданный генератором контекст."""
    state = {"code": code, "content": content, "context": None}
    token = _TRIAL.set(state)
    try:
        yield state
    finally:
        _TRIAL.reset(token)


def template_bytes(subsystem, code: str) -> bytes:
    state = _TRIAL.get()
    if state and state["code"] == code and state["content"] is not None:
        return state["content"]
    _ensure_columns()
    tpl = PrintTemplate.objects.filter(subsystem=subsystem, code=code, is_active=True).first()
    if tpl and tpl.template_file:
        try:
            with tpl.template_file.open("rb") as fh:
                return fh.read()
        except OSError:
            pass
    return BUILTIN[code][1]()


def render(subsystem, code: str, context: dict) -> bytes:
    context = {**DEFAULT_SIGNER, **context}
    state = _TRIAL.get()
    if state and state["code"] == code:
        state["context"] = context
    return render_docx(template_bytes(subsystem, code), context)
