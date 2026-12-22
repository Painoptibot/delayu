"""Сотрудники из письма УЖВ: учётки, должности и роли контуров.

Ответ на письмо информационно-коммуникационного отдела от 14.10.2026 № 2344/17.
Почта Казариной в письме записана как a.borodaenko@krd.ru.
"""
from __future__ import annotations

from django.contrib.auth import get_user_model

from delayu.models import Organization, Role, SubsystemMembership
from delayu.models_business import Department, Position, UserAssignment, UserProfile

User = get_user_model()

# username, email, first, last, middle, phone, position, department code or "", role
LETTER_STAFF = (
    (
        "i.ananko",
        "i.ananko@krd.ru",
        "Ирина",
        "Ананко",
        "Владимировна",
        "218-92-59",
        "Заведующий сектором",
        "sector-1",
        "Сектор № 1",
        "head",
        "uzhv_queue_spec",
    ),
    (
        "v.pashkova",
        "v.pashkova@krd.ru",
        "Вера",
        "Пашкова",
        "Михайловна",
        "218-92-10",
        "Главный специалист",
        "sector-1",
        "Сектор № 1",
        "chief",
        "uzhv_queue_spec",
    ),
    (
        "a.borodaenko",
        "a.borodaenko@krd.ru",
        "Анна",
        "Казарина",
        "Анатольевна",
        "218-92-63",
        "Главный специалист",
        "sector-3",
        "Сектор № 3",
        "chief",
        "uzhv_queue_spec",
    ),
    (
        "g.pogodaeva",
        "g.pogodaeva@krd.ru",
        "Галина",
        "Погодаева",
        "Геннадьевна",
        "218-92-59",
        "Ведущий специалист",
        "",
        "",
        "",
        "uzhv_orphan_spec",
    ),
    (
        "n.burnaeva",
        "n.burnaeva@krd.ru",
        "Наталья",
        "Бурнаева",
        "Ивановна",
        "218-92-43",
        "Главный специалист",
        "legal",
        "Юридический отдел",
        "chief",
        "uzhv_hire_spec",
    ),
    (
        "i.masalykina",
        "i.masalykina@krd.ru",
        "Ирина",
        "Масалыкина",
        "Владимировна",
        "218-92-43",
        "Заведующий сектором",
        "privat",
        "Сектор приватизации",
        "head",
        "uzhv_contract_spec",
    ),
    (
        "i.nelepova",
        "i.nelepova@krd.ru",
        "Ирина",
        "Нелепова",
        "Петровна",
        "218-92-68",
        "Заместитель начальника отдела",
        "",
        "Договоры найма, муниципальный жилфонд и переселение",
        "deputy",
        "uzhv_hire_resettle_spec",
    ),
    (
        "a.grischenko",
        "a.grischenko@krd.ru",
        "Алина",
        "Грищенко",
        "Евгеньевна",
        "218-92-32",
        "Главный специалист",
        "resettlement",
        "Отдел переселения",
        "chief",
        "uzhv_resettle_spec",
    ),
    (
        "e.garmash",
        "e.garmash@krd.ru",
        "Елена",
        "Гармаш",
        "Анатольевна",
        "218-92-00",
        "Начальник отдела",
        "office",
        "Общий отдел",
        "head",
        "uzhv_office_spec",
    ),
    (
        "drudakov",
        "drudakov@krd.ru",
        "Денис",
        "Рудаков",
        "Борисович",
        "",
        "",
        "",
        "Малоимущие, жилищная очередь, молодые семьи и дети-сироты",
        "",
        "uzhv_social_spec",
    ),
    (
        "e.arefeva",
        "e.arefeva@krd.ru",
        "Елена",
        "Арефьева",
        "Николаевна",
        "",
        "",
        "",
        "Договоры найма и муниципальный жилищный фонд",
        "",
        "uzhv_hire_spec",
    ),
    (
        "a.gromov",
        "a.gromov@krd.ru",
        "Артур",
        "Громов",
        "Игоревич",
        "",
        "",
        "",
        "Жилищный контроль и надзор",
        "",
        "uzhv_inspector",
    ),
    (
        "m.kulikova",
        "m.kulikova@krd.ru",
        "Марина",
        "Куликова",
        "Черсуевна",
        "",
        "",
        "",
        "Переселение из аварийного фонда и непригодные помещения",
        "",
        "uzhv_resettle_spec",
    ),
)

DEPARTMENT_MANAGERS = {
    "sector-1": "i.ananko",
    "privat": "i.masalykina",
    "office": "e.garmash",
}


def _gender_for_middle_name(middle_name: str) -> str:
    middle = (middle_name or "").strip().lower()
    if middle.endswith("вич"):
        return UserProfile.Gender.MALE
    if middle.endswith("вна") or middle.endswith("чна"):
        return UserProfile.Gender.FEMALE
    return UserProfile.Gender.UNSPECIFIED


def provision_letter_staff(subsystem, only: set[str] | None = None) -> list[str]:
    """Создаёт или обновляет сотрудников письма. Пароль при создании равен логину."""
    org, _ = Organization.objects.get_or_create(
        subsystem=subsystem,
        code="uzhv",
        defaults={"name": "Управление по жилищным вопросам"},
    )
    created_logins: list[str] = []
    departments: dict[str, Department] = {}
    users_by_login: dict[str, User] = {}

    for row in LETTER_STAFF:
        (
            username,
            email,
            first_name,
            last_name,
            middle_name,
            phone,
            position_title,
            dept_code,
            dept_name,
            position_code,
            role_code,
        ) = row
        if only is not None and username not in only:
            continue
        role = Role.objects.get(subsystem=subsystem, code=role_code)
        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                "email": email,
                "first_name": first_name,
                "last_name": last_name,
                "is_active": True,
            },
        )
        user.email = email
        user.first_name = first_name
        user.last_name = last_name
        user.is_active = True
        if created:
            user.set_password(username)
            created_logins.append(username)
        user.save()
        users_by_login[username] = user

        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.middle_name = middle_name
        profile.gender = _gender_for_middle_name(middle_name)
        profile.phone_work = phone
        profile.phone_internal = phone
        profile.position_title = position_title
        profile.department_text = dept_name
        profile.active_subsystem = subsystem
        profile.save()

        SubsystemMembership.objects.filter(user=user, subsystem=subsystem).exclude(role=role).delete()
        membership, _ = SubsystemMembership.objects.update_or_create(
            user=user,
            subsystem=subsystem,
            organization=org,
            role=role,
            defaults={"is_default": True},
        )
        SubsystemMembership.objects.filter(user=user).exclude(pk=membership.pk).update(is_default=False)
        if created:
            from delayu.services.staff_registration_mail import (
                schedule_staff_registration,
                sections_for_role,
            )

            schedule_staff_registration(user, password=username, sections=sections_for_role(role))

        if not dept_code:
            continue
        department, _ = Department.objects.get_or_create(
            organization=org,
            code=dept_code,
            defaults={"name": dept_name},
        )
        if department.name != dept_name:
            department.name = dept_name
            department.save(update_fields=["name"])
        departments[dept_code] = department
        position, _ = Position.objects.get_or_create(
            department=department,
            code=position_code,
            defaults={"name": position_title, "headcount": 1},
        )
        if position.name != position_title:
            position.name = position_title
            position.save(update_fields=["name"])
        assignment = UserAssignment.objects.filter(user=user).first()
        if assignment:
            assignment.department = department
            assignment.position = position
            assignment.save(update_fields=["department", "position"])
        else:
            UserAssignment.objects.create(user=user, department=department, position=position)

    for dept_code, username in DEPARTMENT_MANAGERS.items():
        department = departments.get(dept_code)
        manager = users_by_login.get(username)
        if department and manager and department.manager_id != manager.pk:
            department.manager = manager
            department.save(update_fields=["manager"])
    return created_logins
