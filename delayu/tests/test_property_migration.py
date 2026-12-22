import csv
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from delayu.models import Subsystem
from delayu.models_property import (
    PropertyAttachment,
    PropertyObject,
    PropertyRight,
    PropertySubject,
    PropertyVersion,
)
from delayu.models_property_contracts import LeaseContract, PropertyAccrual
from delayu.models_property_migration import LegacyIdMap, MigrationIssue, MigrationRun
from delayu.models_property_payments import Payment
from delayu.services import property_migration as mig
from delayu.services.property_debt import contract_balance
from delayu.services.property_saumi_synth import generate
from delayu.tests.property_fixtures import _runtime_ddl_per_test  # noqa: F401

User = get_user_model()
TRANSITION = date(2027, 1, 1)


@pytest.fixture
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / "media")
    call_command("seed_property", verbosity=0)
    return Subsystem.objects.get(code="property-krd")


@pytest.fixture
def admin_user(demo):
    return User.objects.get(username="prop_admin")


@pytest.fixture
def target(demo):
    """Пустая подсистема — как в день перехода."""
    return Subsystem.objects.create(code="property-saumi-test", name="Перенос SAUMI (тест)",
                                    status=Subsystem.Status.ACTIVE)


def read_table(path):
    with path.open(encoding="cp1251", newline="") as fh:
        return list(csv.reader(fh, delimiter=";"))


def write_table(path, rows):
    with path.open("w", encoding="cp1251", newline="") as fh:
        csv.writer(fh, delimiter=";").writerows(rows)


def migrate(subsystem, src, user, **kwargs):
    return mig.run_migration(subsystem, source=f"csv:{src}", transition_date=TRANSITION, user=user, **kwargs)


def counts(subsystem):
    return {
        "subjects": PropertySubject.objects.filter(subsystem=subsystem).count(),
        "objects": PropertyObject.objects.filter(subsystem=subsystem).count(),
        "versions": PropertyVersion.objects.filter(object__subsystem=subsystem).count(),
        "rights": PropertyRight.objects.filter(object__subsystem=subsystem).count(),
        "contracts": LeaseContract.objects.filter(subsystem=subsystem).count(),
        "accruals": PropertyAccrual.objects.filter(contract__subsystem=subsystem).count(),
        "payments": Payment.objects.filter(subsystem=subsystem).count(),
        "attachments": PropertyAttachment.objects.filter(object__subsystem=subsystem).count(),
    }


def test_clean_run_reconciles_and_repeat_is_idempotent(target, admin_user, tmp_path):
    src = tmp_path / "saumi"
    generate(src, objects=400, seed=3, transition=TRANSITION)
    before = counts(target)
    run = migrate(target, src, admin_user)
    assert run.status == MigrationRun.Status.DONE
    assert run.stages_done == list(mig.STAGES)
    assert run.verify["ok"], run.verify
    assert not run.issues.filter(level=MigrationIssue.Level.ERROR).exists()
    after = counts(target)
    assert after["objects"] - before["objects"] == 400
    assert after["attachments"] - before["attachments"] == 4
    assert all(e["diff"] == 0 for e in run.verify["entities"])
    assert run.verify["balance_diffs"] == 0
    assert run.verify["balance_totals"]["source_debt"] == run.verify["balance_totals"]["target_debt"]

    numbers = list(PropertyObject.objects.filter(subsystem=target).values_list("reg_number", flat=True))
    assert len(numbers) == len(set(numbers))

    again = migrate(target, src, admin_user)
    assert again.verify["ok"]
    assert counts(target) == after
    for entity, stats in again.stats.items():
        assert stats.get("created", 0) == 0, entity
        assert stats.get("updated", 0) == 0, entity


def test_balances_become_opening_accruals_and_advances(target, admin_user, tmp_path):
    src = tmp_path / "saumi"
    generate(src, objects=400, seed=3, transition=TRANSITION)
    migrate(target, src, admin_user)
    saldo = read_table(src / "SALDO.csv")[1:]
    day = TRANSITION - timedelta(days=1)
    seen_debt = seen_advance = False
    for _, dog_id, _, debt, peni in saldo:
        debt, peni = Decimal(debt.replace(",", ".")), Decimal(peni.replace(",", "."))
        contract = LeaseContract.objects.get(subsystem=target, legacy_id=dog_id)
        balance = contract_balance(contract, day)
        assert balance["debt"] == debt
        assert balance["penalty_debt"] == peni
        if debt > 0:
            seen_debt = True
            assert contract.accruals.filter(kind=PropertyAccrual.Kind.OPENING, amount=debt, due_date=day).exists()
        if debt < 0:
            seen_advance = True
            assert Payment.objects.filter(subsystem=target, doc_number__startswith="SAUMI-", amount=-debt).exists()
        ob = contract.obligations.first()
        assert ob.accrued_to is not None and ob.accrued_to < TRANSITION
    assert seen_debt and seen_advance


def test_changed_and_removed_rows(target, admin_user, tmp_path):
    src = tmp_path / "saumi"
    generate(src, objects=300, seed=5, transition=TRANSITION)
    migrate(target, src, admin_user)

    objects = read_table(src / "OBJECTS.csv")
    name_col = objects[0].index("NAME")
    objects[1][name_col] = "Нежилое здание (уточнено)"
    write_table(src / "OBJECTS.csv", objects)
    saldo = read_table(src / "SALDO.csv")
    dropped = saldo.pop(1)
    write_table(src / "SALDO.csv", saldo)

    run = migrate(target, src, admin_user)
    assert run.stats["object"]["updated"] == 1
    assert run.stats["balance"]["missing"] == 1
    assert run.verify["ok"], run.verify
    obj = PropertyObject.objects.get(subsystem=target, legacy_id=objects[1][0])
    assert obj.name == "Нежилое здание (уточнено)"
    assert obj.versions.filter(valid_to__isnull=True).get().data["name"] == obj.name
    contract = LeaseContract.objects.get(subsystem=target, legacy_id=dropped[1])
    assert not contract.accruals.filter(kind__in=[PropertyAccrual.Kind.OPENING, PropertyAccrual.Kind.OPENING_PENALTY]).exists()
    assert not LegacyIdMap.objects.filter(subsystem=target, entity="balance", legacy_id=dropped[0]).exists()


def test_history_chain(target, admin_user, tmp_path):
    src = tmp_path / "saumi"
    generate(src, objects=300, seed=2, transition=TRANSITION)
    migrate(target, src, admin_user)
    history = read_table(src / "OBJECT_HISTORY.csv")
    obj_id = history[1][history[0].index("OBJ_ID")]
    obj = PropertyObject.objects.get(subsystem=target, legacy_id=obj_id)
    versions = list(obj.versions.order_by("valid_from"))
    assert len(versions) >= 2
    assert versions[0].valid_from == obj.included_at
    for prev, nxt in pairwise(versions):
        assert prev.valid_to == nxt.valid_from
        assert nxt.changed_fields
    assert versions[-1].valid_to is None


def test_defects_are_reported(target, admin_user, tmp_path):
    src = tmp_path / "saumi"
    generate(src, objects=200, seed=4, defects=True, transition=TRANSITION)
    run = migrate(target, src, admin_user)
    assert run.status == MigrationRun.Status.DONE
    assert not run.verify["ok"]
    messages = list(run.issues.values_list("entity", "level", "message"))
    assert any(e == "object" and "справочнике" in m for e, _, m in messages)
    assert any(e == "object" and "кадастровый номер" in m and lv == "warning" for e, lv, m in messages)
    assert any(e == "contract" and "не распознана" in m for e, _, m in messages)
    assert any(e == "right" and "не загружен" in m for e, _, m in messages)
    assert run.stats["object"]["rejected"] == 2
    content = mig.verify_xlsx(run)
    assert content[:2] == b"PK"


def test_structure_check_and_busy_run(target, admin_user, tmp_path):
    src = tmp_path / "saumi"
    generate(src, objects=50, seed=1, transition=TRANSITION)
    objects = read_table(src / "OBJECTS.csv")
    col = objects[0].index("NAME")
    write_table(src / "OBJECTS.csv", [[c for i, c in enumerate(r) if i != col] for r in objects])
    with pytest.raises(mig.MigrationError, match="NAME"):
        migrate(target, src, admin_user)
    failed = MigrationRun.objects.get(subsystem=target)
    assert failed.status == MigrationRun.Status.FAILED

    running = mig.start_run(target, source=f"csv:{src}", transition_date=TRANSITION, user=admin_user)
    with pytest.raises(mig.MigrationError, match="не завершён"):
        mig.start_run(target, source=f"csv:{src}", transition_date=TRANSITION, user=admin_user)
    mig.abort_run(target, running.number)
    assert mig.start_run(target, source=f"csv:{src}", transition_date=TRANSITION, user=admin_user).number == 3


def test_mapping_validation():
    mapping = mig.load_mapping()
    mig.validate_mapping(mapping)
    broken = {**mapping, "entities": [{**mapping["entities"][0], "fields": {"kind": {"column": "X", "dict": "nope"}}}]}
    with pytest.raises(mig.MigrationError, match="nope"):
        mig.validate_mapping(broken)


def test_command_runs(target, admin_user, tmp_path):
    src = tmp_path / "saumi"
    call_command("property_saumi_synth", str(src), "--objects", "100", verbosity=0)
    call_command("property_migrate", "--source", f"csv:{src}", "--subsystem", target.code,
                 "--transition-date", "2027-01-01", "--user", "prop_admin", verbosity=0)
    run = MigrationRun.objects.get(subsystem=target)
    assert run.verify["ok"]


def test_p11_pages(client, demo, admin_user, tmp_path, monkeypatch):
    """Перенос в заполненную подсистему: совпавшие реестровые номера попадают в протокол, демо-данные не меняются."""
    monkeypatch.setattr("delayu.services.security_policy.requires_2fa", lambda user: False)
    demo_objects = set(PropertyObject.objects.filter(subsystem=demo).values_list("pk", "reg_number", "name"))
    src = tmp_path / "saumi"
    generate(src, objects=100, seed=1, defects=True, transition=TRANSITION)
    run = migrate(demo, src, admin_user)
    assert demo_objects <= set(PropertyObject.objects.filter(subsystem=demo).values_list("pk", "reg_number", "name"))
    client.force_login(admin_user)
    for url in (reverse("property-migration"), reverse("property-migration-run", args=[run.pk]),
                reverse("property-migration-run", args=[run.pk]) + "?level=error&entity=object"):
        assert client.get(url).status_code == 200, url
    resp = client.get(reverse("property-migration-run", args=[run.pk]) + "?export=xlsx")
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("application/vnd.openxmlformats")
    issue = run.issues.filter(level=MigrationIssue.Level.ERROR).first()
    resp = client.post(reverse("property-migration-run", args=[run.pk]),
                       {"action": "resolve", "issue": issue.pk, "resolution": "Исправить вид в SAUMI до переноса"})
    assert resp.status_code == 302
    issue.refresh_from_db()
    assert issue.resolved

    client.force_login(User.objects.get(username="prop_finance"))
    assert client.get(reverse("property-migration")).status_code == 403
