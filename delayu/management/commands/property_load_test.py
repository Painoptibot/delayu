"""Нагрузочная проверка «АИС Имущество»: объём данных по ТЗ и одновременная работа пользователей.

prepare — наполняет отдельную (не рабочую!) базу: синтетическая выгрузка SAUMI через штатный перенос
и история начислений и платежей за 10 лет. run — сценарии пользователей по HTTP к запущенному серверу.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import statistics
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from importlib import import_module
from pathlib import Path

import httpx
from django.conf import settings
from django.contrib.auth import (
    BACKEND_SESSION_KEY,
    HASH_SESSION_KEY,
    SESSION_KEY,
    get_user_model,
)
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from delayu.models import (
    FinancialObligation,
    LeaseContract,
    Payment,
    PaymentAllocation,
    PropertyAccrual,
    PropertyObject,
    PropertySubject,
    Subsystem,
)
from delayu.services.property_accrual import month_end

SUBSYSTEM = "property-krd"
REASON = "Нагрузочные данные"
CHUNK = 5000

# (сценарий, пользователь, вес); адрес строится в _url по данным базы
SCENARIOS = [
    ("Обзор контура", "prop_viewer", 4),
    ("Реестр: список", "prop_registry", 12),
    ("Реестр: подраздел", "prop_registry", 8),
    ("Реестр: поиск", "prop_registry", 8),
    ("Карточка объекта", "prop_registry", 14),
    ("Субъекты: поиск", "prop_registry", 4),
    ("Договоры: список", "prop_lease", 8),
    ("Карточка договора", "prop_lease", 10),
    ("Платежи: список", "prop_finance", 8),
    ("Задолженность по договорам", "prop_finance", 4),
    ("ОСВ", "prop_finance", 3),
    ("Должники", "prop_legal", 3),
    ("Каталог отчётов", "prop_finance", 2),
    ("Журнал интеграций", "prop_registry", 2),
]


def _pages(rows: int, cap: int, per_page: int = 50) -> int:
    """Номер последней гарантированно существующей страницы списка (с запасом на фильтры по умолчанию)."""
    return max(1, min(cap, rows // (per_page * 2)))


class Command(BaseCommand):
    help = "Нагрузочная проверка контура: prepare — объём данных в отдельной базе, run — пользователи по HTTP"

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)
        prep = sub.add_parser("prepare", help="Наполнить базу: объекты через перенос SAUMI и 10 лет начислений")
        prep.add_argument("--objects", type=int, default=210_000)
        prep.add_argument("--years", type=int, default=10)
        prep.add_argument("--seed", type=int, default=7)
        run = sub.add_parser("run", help="Сценарии пользователей по HTTP")
        run.add_argument("--base-url", default="http://127.0.0.1:8000",
                         help="Адрес сервера; несколько через запятую — пользователи распределяются по процессам")
        run.add_argument("--users", type=int, default=56)
        run.add_argument("--duration", type=int, default=300, help="Секунд")
        run.add_argument("--think", type=float, default=3.0, help="Пауза пользователя между действиями, с")
        run.add_argument("--report", default="", help="Файл отчёта JSON")

    def handle(self, *args, **options):
        if options["action"] == "prepare":
            self.prepare(options)
        else:
            self.run(options)

    # --- объём данных ------------------------------------------------------------------------------

    def prepare(self, o):
        if os.getenv("DELAYU_LOAD_TEST") != "1":
            raise CommandError("Только для отдельной базы нагрузочной проверки: задайте DELAYU_LOAD_TEST=1")
        db = connection.settings_dict["NAME"]
        self.stdout.write(f"База: {db}")
        started = time.monotonic()
        call_command("seed_property", no_demo_data=True, verbosity=0)
        subsystem = Subsystem.objects.get(code=SUBSYSTEM)
        transition = timezone.localdate().replace(day=1)
        if not PropertyObject.objects.filter(subsystem=subsystem, legacy_id__regex=r"^\d+$").exists():
            with tempfile.TemporaryDirectory() as tmp:
                call_command("property_saumi_synth", tmp, objects=o["objects"], seed=o["seed"], transition=transition,
                             stdout=self.stdout)
                call_command("property_migrate", source=f"csv:{tmp}", transition_date=transition, subsystem=SUBSYSTEM,
                             user="prop_admin", stdout=self.stdout)
        self.stdout.write(f"Перенос: {time.monotonic() - started:.0f} с")
        mark = time.monotonic()
        stats = self.history(subsystem, transition, o["years"], random.Random(o["seed"]))
        self.stdout.write(f"История: начислений {stats['accruals']}, платежей {stats['payments']} "
                          f"за {time.monotonic() - mark:.0f} с")
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE")
        self.stdout.write(self.style.SUCCESS(f"Готово за {time.monotonic() - started:.0f} с: " + json.dumps(
            self.volume(subsystem), ensure_ascii=False)))

    def history(self, subsystem, transition: date, years: int, rng: random.Random) -> dict:
        """Ежемесячные начисления до даты перехода и оплата 9 из 10 начислений с разноской."""
        if PropertyAccrual.objects.filter(contract__subsystem=subsystem, reason=REASON).exists():
            return {"accruals": 0, "payments": 0}
        first = date(transition.year - years, transition.month, 1)
        obligations = (FinancialObligation.objects.filter(contract__subsystem=subsystem, contract__legacy_id__regex=r"^\d+$")
                       .select_related("contract__tenant").prefetch_related("terms"))
        accruals, payments = [], []
        for ob in obligations.iterator(chunk_size=500):
            terms = sorted(ob.terms.all(), key=lambda t: t.valid_from)
            annual = Decimal(str(terms[-1].params.get("annual_amount", 0))) if terms else Decimal(0)
            if annual <= 0:
                continue
            monthly = (annual / 12).quantize(Decimal("0.01"))
            day = max(first, ob.date_from.replace(day=1))
            end = min(transition - timedelta(days=1), ob.date_to or transition)
            tenant = ob.contract.tenant
            while day <= end:
                due = day.replace(day=min(ob.due_day or 10, 28))
                accruals.append(PropertyAccrual(obligation=ob, contract=ob.contract, period_from=day, period_to=month_end(day),
                                                due_date=due, posted_on=day, amount=monthly, reason=REASON))
                if rng.random() < 0.9:
                    paid = due - timedelta(days=rng.randint(0, 9))
                    key = f"load:{ob.pk}:{day:%Y%m}"
                    payments.append((ob, Payment(
                        subsystem=subsystem, date=paid, amount=monthly, doc_number=str(rng.randint(1, 9999)), doc_date=paid,
                        payer_name=tenant.name[:512], payer_inn=tenant.inn, kbk=ob.kbk, oktmo=ob.oktmo,
                        purpose=f"Арендная плата по договору {ob.contract.number} за {day:%m.%Y}",
                        fingerprint=hashlib.sha256(key.encode()).hexdigest(), status=Payment.Status.ALLOCATED,
                        contract=ob.contract, match_rule=REASON)))
                day = month_end(day) + timedelta(days=1)
            if len(accruals) >= CHUNK:
                self._flush(accruals, payments)
                accruals, payments = [], []
        self._flush(accruals, payments)
        return {"accruals": PropertyAccrual.objects.filter(contract__subsystem=subsystem, reason=REASON).count(),
                "payments": Payment.objects.filter(subsystem=subsystem, match_rule=REASON).count()}

    def _flush(self, accruals, payments):
        PropertyAccrual.objects.bulk_create(accruals, batch_size=CHUNK)
        created = Payment.objects.bulk_create([p for _, p in payments], batch_size=CHUNK)
        PaymentAllocation.objects.bulk_create([
            PaymentAllocation(payment=p, contract=ob.contract, obligation=ob, amount=p.amount, posted_on=p.date, auto=True,
                              rule=REASON)
            for (ob, _), p in zip(payments, created, strict=True)], batch_size=CHUNK)

    def volume(self, subsystem) -> dict:
        return {
            "объектов": PropertyObject.objects.filter(subsystem=subsystem).count(),
            "субъектов": PropertySubject.objects.filter(subsystem=subsystem).count(),
            "договоров": LeaseContract.objects.filter(subsystem=subsystem).count(),
            "начислений": PropertyAccrual.objects.filter(contract__subsystem=subsystem).count(),
            "платежей": Payment.objects.filter(subsystem=subsystem).count(),
        }

    # --- пользователи -------------------------------------------------------------------------------

    def run(self, o):
        subsystem = Subsystem.objects.get(code=SUBSYSTEM)
        data = {
            "objects": list(PropertyObject.objects.filter(subsystem=subsystem).order_by("?").values_list("pk", flat=True)[:5000]),
            "contracts": list(LeaseContract.objects.filter(subsystem=subsystem).order_by("?").values_list("pk", flat=True)[:2000]),
            "words": ["Красная", "Северная", "школа", "23:43", "помещение", "Садовая", "гараж", "1.2-0001"],
            "pages": {
                "registry": _pages(PropertyObject.objects.filter(subsystem=subsystem).count(), 40),
                "contracts": _pages(LeaseContract.objects.filter(subsystem=subsystem).count(), 10),
                "payments": _pages(Payment.objects.filter(subsystem=subsystem).count(), 50),
            },
        }
        if not data["objects"] or not data["contracts"]:
            raise CommandError("В базе нет объектов и договоров — сначала prepare")
        cookies = {u: self._session(u) for u in {s[1] for s in SCENARIOS}}
        names = [s[0] for s in SCENARIOS]
        weights = [s[2] for s in SCENARIOS]
        users = {s[0]: s[1] for s in SCENARIOS}
        timings: dict[str, list[float]] = defaultdict(list)
        errors: dict[str, list[str]] = defaultdict(list)
        lock = threading.Lock()
        stop_at = time.monotonic() + o["duration"]

        def worker(n: int):
            rng = random.Random(n)
            base_urls = [u.strip() for u in o["base_url"].split(",") if u.strip()]
            with httpx.Client(base_url=base_urls[n % len(base_urls)], timeout=120, follow_redirects=False) as client:
                time.sleep(rng.uniform(0, o["think"]))
                while time.monotonic() < stop_at:
                    name = rng.choices(names, weights)[0]
                    url = self._url(name, data, rng)
                    client.cookies.clear()
                    begin = time.perf_counter()
                    try:
                        status = client.get(url, headers={"Cookie": f"{settings.SESSION_COOKIE_NAME}={cookies[users[name]]}"}).status_code
                        problem = "" if status == 200 else f"HTTP {status} {url}"
                    except httpx.HTTPError as exc:
                        problem = f"{type(exc).__name__} {url}"
                    spent = time.perf_counter() - begin
                    with lock:
                        if problem:
                            errors[name].append(problem)
                        else:
                            timings[name].append(spent)
                    time.sleep(rng.expovariate(1 / o["think"]) if o["think"] else 0)

        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=o["users"]) as pool:
            list(pool.map(worker, range(o["users"])))
        elapsed = time.monotonic() - started
        report = self._report(timings, errors, elapsed, o)
        if o["report"]:
            Path(o["report"]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    def _session(self, username: str) -> str:
        user = get_user_model().objects.get(username=username)
        store = import_module(settings.SESSION_ENGINE).SessionStore()
        store[SESSION_KEY] = str(user.pk)
        store[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
        store[HASH_SESSION_KEY] = user.get_session_auth_hash()
        store.create()
        return store.session_key

    def _url(self, name: str, data: dict, rng: random.Random) -> str:
        if name == "Обзор контура":
            return reverse("property-hub")
        if name == "Реестр: список":
            return f"{reverse('property-registry')}?page={rng.randint(1, data['pages']['registry'])}"
        if name == "Реестр: подраздел":
            return f"{reverse('property-registry')}?subsection={rng.choice(['1.1', '1.2', '1.3', '2.3', '3'])}"
        if name == "Реестр: поиск":
            return f"{reverse('property-registry')}?q={rng.choice(data['words'])}"
        if name == "Карточка объекта":
            return reverse("property-object-detail", kwargs={"pk": rng.choice(data["objects"])})
        if name == "Субъекты: поиск":
            return f"{reverse('property-subjects')}?q={rng.choice(['ООО', 'Демо', '2310', 'ИП'])}"
        if name == "Договоры: список":
            return f"{reverse('property-contracts')}?page={rng.randint(1, data['pages']['contracts'])}"
        if name == "Карточка договора":
            return reverse("property-contract-detail", kwargs={"pk": rng.choice(data["contracts"])})
        if name == "Платежи: список":
            return f"{reverse('property-payments')}?page={rng.randint(1, data['pages']['payments'])}"
        if name == "Задолженность по договорам":
            return reverse("property-debts")
        if name == "ОСВ":
            return reverse("property-osv")
        if name == "Должники":
            return reverse("property-debtors")
        if name == "Каталог отчётов":
            return reverse("property-reports")
        return reverse("property-integrations")

    def _report(self, timings, errors, elapsed: float, o) -> dict:
        rows, total, failed = [], 0, 0
        self.stdout.write(f"Пользователей {o['users']}, {elapsed:.0f} с, пауза {o['think']} с, сервер {o['base_url']}")
        self.stdout.write(f"{'Сценарий':32} {'запросов':>8} {'медиана':>8} {'95%':>8} {'макс':>8} {'ошибок':>7}")
        for name, _, _ in SCENARIOS:
            values = sorted(timings.get(name, []))
            bad = errors.get(name, [])
            total += len(values)
            failed += len(bad)
            if not values and not bad:
                continue
            p95 = values[min(len(values) - 1, int(len(values) * 0.95))] if values else 0
            row = {"scenario": name, "requests": len(values), "median": statistics.median(values) if values else 0,
                   "p95": p95, "max": values[-1] if values else 0, "errors": len(bad), "error_samples": bad[:3]}
            rows.append(row)
            self.stdout.write(f"{name:32} {row['requests']:>8} {row['median']:>8.2f} {row['p95']:>8.2f} "
                              f"{row['max']:>8.2f} {row['errors']:>7}")
        all_values = sorted(v for vs in timings.values() for v in vs)
        p95 = all_values[min(len(all_values) - 1, int(len(all_values) * 0.95))] if all_values else 0
        summary = {"users": o["users"], "duration": round(elapsed), "requests": total, "errors": failed,
                   "rps": round(total / elapsed, 2) if elapsed else 0, "p95": round(p95, 3), "scenarios": rows}
        self.stdout.write(f"Итого: запросов {total}, ошибок {failed}, {summary['rps']} запросов/с, 95% — {p95:.2f} с")
        for row in rows:
            for sample in row["error_samples"]:
                self.stdout.write(f"  {row['scenario']}: {sample}")
        return summary
