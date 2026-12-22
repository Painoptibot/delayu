from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command

from delayu.models import Subsystem
from delayu.models_property import PropertyObject, PropertySubject
from delayu.models_property_contracts import LeaseContract, PenaltyRule
from delayu.models_property_payments import (
    Payment,
    PaymentAllocation,
    PaymentRefund,
    PropertySettings,
)
from delayu.services import property_contracts as pc
from delayu.services import property_payments as pay
from delayu.services import property_settlement as st
from delayu.services.property_accrual import accrue
from delayu.services.property_debt import contract_balance
from delayu.services.property_penalty import accrue_penalty, compute
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

D = Decimal


@pytest.fixture
def demo(db):
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


def _tenant(subsystem, inn, name="ООО «Плательщик»"):
    return PropertySubject.objects.create(subsystem=subsystem, kind=PropertySubject.Kind.LEGAL, inn=inn, name=name)


def _contract(subsystem, tenant, number, *, penalty=True, accrue_to=date(2026, 3, 31)):
    mo = PropertySubject.objects.get(subsystem=subsystem, inn="2310032246")
    premise = PropertyObject.objects.get(subsystem=subsystem, legacy_id="demo-premise")
    rule = PenaltyRule.objects.get(subsystem=subsystem, code="percent_01") if penalty else None
    contract = pc.create_contract(
        subsystem,
        fields={"number": number, "signed_at": date(2026, 1, 1), "kind": LeaseContract.Kind.LEASE_TREASURY,
                "lessor": mo, "tenant": tenant, "date_from": date(2026, 1, 1), "date_to": date(2026, 12, 31)},
        items=[{"object": premise}], obligation={"penalty_rule": rule, "due_day": 10, "kbk": "92311105074040000120"},
        params={"annual_amount": "120000"},
    )
    pc.activate(contract)
    accrue(contract.obligations.get(), accrue_to)
    return contract


def _pay(subsystem, amount, day, inn, purpose="", uin="", number="1"):
    payment, _ = pay.create_payment(subsystem, {"date": day, "amount": amount, "payer_inn": inn, "purpose": purpose,
                                                "uin": uin, "doc_number": number})
    return payment


CLIENT_BANK = """1CClientBankExchange
ВерсияФормата=1.03
Кодировка=Windows
СекцияДокумент=Платежное поручение
Номер=101
Дата=05.02.2026
Сумма=10000.00
ПлательщикИНН=2310777001
Плательщик1=ООО «Плательщик»
ДатаПоступило=06.02.2026
ПоказательКБК=92311105074040000120
ОКАТО=03701000
Код=0
НазначениениеПлатежа=лишнее
НазначениеПлатежа=Арендная плата по договору № Т-1/2026 за февраль
КонецДокумента
СекцияДокумент=Платежное поручение
Номер=7
Дата=06.02.2026
Сумма=500,50
ПлательщикИНН=7700000000
Плательщик1=Неизвестный
ДатаПоступило=07.02.2026
НазначениеПлатежа=Оплата
КонецДокумента
КонецФайла
"""


def test_client_bank_import_autoallocation_and_duplicates(demo):
    contract = _contract(demo, _tenant(demo, "2310777001"), "Т-1/2026")
    _contract(demo, PropertySubject.objects.get(subsystem=demo, inn="2310777001"), "Т-2/2026")
    content = CLIENT_BANK.encode("cp1251")
    batch = pay.import_statement(demo, content, "vypiska.txt")
    assert (batch.total, batch.created, batch.allocated) == (2, 2, 1)
    assert batch.period_from == date(2026, 2, 6)
    p = Payment.objects.get(subsystem=demo, doc_number="101")
    assert p.contract == contract and p.status == Payment.Status.ALLOCATED
    assert p.match_rule == "ИНН и номер договора в назначении"
    assert p.amount == D("10000.00") and p.oktmo == "03701000" and p.uin == ""
    unknown = Payment.objects.get(subsystem=demo, doc_number="7")
    assert unknown.status == Payment.Status.UNALLOCATED and "нет договоров" in unknown.match_rule
    with pytest.raises(pay.PaymentError):
        pay.import_statement(demo, content, "vypiska.txt")
    again = pay.import_statement(demo, content + b"\r\n", "vypiska-2.txt")
    assert again.duplicates == 2 and again.created == 0


def test_table_import_csv(demo):
    _contract(demo, _tenant(demo, "2310777002"), "Т-3/2026")
    csv_text = ("Дата;Номер п/п;Сумма;ИНН плательщика;Плательщик;КБК;УИН;Назначение платежа\n"
                "10.02.2026;55;1 500,00;2310777002;ООО;92311105074040000120;;аренда\n"
                "bad;56;10;2310777002;;;;\n")
    batch = pay.import_statement(demo, csv_text.encode("utf-8"), "payments.csv")
    assert batch.created == 1 and batch.allocated == 1
    assert "Строка 3" in batch.protocol
    p = Payment.objects.get(subsystem=demo, doc_number="55")
    assert p.amount == D("1500.00") and p.match_rule == "ИНН и единственный действующий договор"


def test_match_by_uin_and_queue(demo):
    tenant = _tenant(demo, "2310777003")
    c1 = _contract(demo, tenant, "Т-4/2026")
    _contract(demo, tenant, "Т-5/2026")
    accrual = c1.accruals.order_by("period_from").first()
    accrual.uin = "0" * 5 + "12345678901234567890"
    accrual.save()
    by_uin = _pay(demo, 100, date(2026, 2, 1), "", uin=accrual.uin, number="u1")
    assert pay.match_contract(by_uin) == (c1, "УИН начисления")
    ambiguous = _pay(demo, 100, date(2026, 2, 1), "2310777003", purpose="аренда", number="u2")
    contract, reason = pay.match_contract(ambiguous)
    assert contract is None and "номер в назначении не найден" in reason


def test_allocation_order_and_advance(demo):
    contract = _contract(demo, _tenant(demo, "2310777004"), "Т-6/2026")
    ob = contract.obligations.get()
    accrue_penalty(ob, date(2026, 3, 31))
    penalty = pay.penalty_accrued(ob)
    assert penalty > 0
    # сначала основной долг (по умолчанию): 30 000 долга, остаток — на пени
    p1 = _pay(demo, 30000 + 100, date(2026, 4, 1), "2310777004", number="a1")
    allocs = pay.allocate(p1, contract)
    assert [(a.kind, a.amount) for a in allocs] == [("debt", D(30000)), ("penalty", D(100))]
    # сначала пени: остаток пени, затем аванс
    settings = PropertySettings.objects.get(subsystem=demo)
    settings.allocation_order = "penalty_first"
    settings.save()
    p2 = _pay(demo, 5000, date(2026, 4, 2), "2310777004", number="a2")
    allocs = pay.allocate(p2, contract)
    assert allocs[0].kind == "penalty" and allocs[0].amount == penalty - 100
    assert allocs[-1].kind == "debt" and "аванс" in allocs[-1].rule
    balance = contract_balance(contract)
    assert balance["penalty_debt"] == 0 and balance["debt"] == -(5000 - (penalty - 100))


def test_penalty_uses_actual_payments(demo):
    contract = _contract(demo, _tenant(demo, "2310777005"), "Т-7/2026", accrue_to=date(2026, 1, 31))
    ob = contract.obligations.get()
    # долг 10 000 со сроком 10.01; 0,1 % в день
    assert compute(ob, date(2026, 1, 30))["amount"] == D("200.00")
    payment = _pay(demo, 10000, date(2026, 1, 20), "2310777005", number="p1")
    pay.allocate(payment, contract)
    assert compute(ob, date(2026, 1, 30))["amount"] == D("100.00")


def test_closing_period_posting_and_osv(demo):
    contract = _contract(demo, _tenant(demo, "2310777006"), "Т-8/2026")
    p1 = _pay(demo, 10000, date(2026, 1, 12), "2310777006", number="c1")
    alloc = pay.allocate(p1, contract)[0]
    closing = st.close_period(demo, date(2026, 1, 31))
    bal = closing.balances.get(contract=contract)
    assert (bal.accrued, bal.paid, bal.debt) == (D(10000), D(10000), D(0))
    with pytest.raises(pay.PaymentError):
        pay.cancel_allocation(alloc, reason="ошибка")
    with pytest.raises(pay.PaymentError):
        st.close_period(demo, date(2026, 1, 15))
    # платёж прошлого периода пришёл после закрытия — учитывается в открытом периоде
    late = _pay(demo, 5000, date(2026, 1, 25), "2310777006", number="c2")
    late_alloc = pay.allocate(late, contract)[0]
    assert late_alloc.posted_on == date(2026, 2, 1)
    assert st.verify_closing(closing) == []
    data = st.osv(demo, date(2026, 2, 1), date(2026, 2, 28))
    row = next(r for r in data["rows"] if r["contract"] == contract)
    assert (row["open_debt"], row["accrued"], row["paid"], row["close_debt"]) == (D(0), D(10000), D(5000), D(5000))
    assert st.osv_xlsx(data)[:2] == b"PK"
    assert st.reopen_last(demo) == date(2026, 1, 31)
    pay.cancel_allocation(alloc, reason="ошибка")
    assert Payment.objects.get(pk=p1.pk).status == Payment.Status.UNALLOCATED


def test_statement_reconciliation_receipt(demo):
    contract = _contract(demo, _tenant(demo, "2310777007"), "Т-9/2026")
    pay.allocate(_pay(demo, 12000, date(2026, 2, 5), "2310777007", number="s1"), contract)
    data = st.statement(contract, date(2026, 2, 1), date(2026, 3, 31))
    assert data["opening"]["debt"] == D(10000)
    assert data["closing"]["debt"] == D(10000) + D(20000) - D(12000)
    assert [r["paid"] for r in data["rows"] if r["paid"]] == [D(12000)]
    assert st.statement_xlsx(data)[:2] == b"PK"
    import io

    from docx import Document

    doc = Document(io.BytesIO(st.reconciliation_docx(contract, date(2026, 1, 1), date(2026, 3, 31))))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "АКТ СВЕРКИ" in text and "18 000,00" in text
    settings = pay.settings_for(demo)
    settings.payee_name, settings.payee_inn, settings.bik = "УФК по Краснодарскому краю", "2310000000", "010349101"
    settings.save()
    payload = st.qr_payload(contract, D("18000.00"), "Аренда")
    assert payload.startswith("ST00012|Name=УФК по Краснодарскому краю|") and "|Sum=1800000|" in payload
    assert "|CBC=92311105074040000120|" in payload and "|PayerINN=2310777007" in payload
    assert st.receipt_pdf(contract, D("18000.00"), "Аренда")[:4] == b"%PDF"


def test_clarify_and_refund(demo):
    first = _contract(demo, _tenant(demo, "2310777008"), "Т-10/2026")
    second = _contract(demo, _tenant(demo, "2310777009"), "Т-11/2026")
    payment = _pay(demo, 15000, date(2026, 2, 15), "2310777008", number="r1")
    pay.allocate(payment, first)
    clar = pay.clarify(payment, reason="Письмо плательщика", contract=second, kbk="92311105074040000120")
    payment.refresh_from_db()
    assert payment.contract == second and clar.old_values["contract"] == str(first)
    assert not PaymentAllocation.objects.filter(payment=payment, contract=first, cancelled_at__isnull=True).exists()
    with pytest.raises(pay.PaymentError):
        pay.create_refund(payment, amount=D(100), reason="Переплата")
    pay.cancel_all(payment, reason="К возврату")
    refund = pay.create_refund(payment, amount=D(15000), reason="Переплата", recipient="р/с ...")
    payment.refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED
    pay.set_refund_status(refund, PaymentRefund.Status.APPROVED)
    pay.set_refund_status(refund, PaymentRefund.Status.PAID, date(2026, 3, 1))
    with pytest.raises(pay.PaymentError):
        pay.set_refund_status(refund, PaymentRefund.Status.DRAFT)


def test_debt_report_groups(demo):
    contract = _contract(demo, _tenant(demo, "2310777010"), "Т-12/2026")
    pay.allocate(_pay(demo, 50000, date(2026, 1, 5), "2310777010", number="d1"), contract)
    data = st.debt_report(demo, date(2026, 3, 31), group="property")
    row = next(r for r in data["rows"] if r["contract"] == contract)
    assert row["debt"] == D(-20000)
    assert data["payable"] >= D(20000)
    assert st.debt_xlsx(data)[:2] == b"PK"
