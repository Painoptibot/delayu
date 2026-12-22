"""Новое название постановления в карточке УЖВ — проверка в АИС МПА."""
from __future__ import annotations

import logging
import sys

from django.conf import settings
from django.db.models.signals import post_save

logger = logging.getLogger("delayu.uzhv.mpa")


def _enabled() -> bool:
    if "pytest" in sys.modules:
        return False
    return bool(getattr(settings, "MPA_API_USERNAME", "") and getattr(settings, "MPA_API_PASSWORD", ""))


def _check(subsystem, *texts) -> None:
    if not _enabled() or subsystem is None:
        return
    try:
        from delayu.services.uzhv_mpa import fetch_new_names

        fetch_new_names(subsystem, *texts)
    except Exception:
        logger.exception("mpa check failed")


def on_building_save(sender, instance, **kwargs):
    _check(instance.subsystem, instance.reconstruction_program, instance.notes)


def on_contract_save(sender, instance, **kwargs):
    _check(instance.subsystem, instance.notes)


def connect() -> None:
    from delayu.models import HousingContract, MunicipalBuilding

    post_save.connect(on_building_save, sender=MunicipalBuilding, dispatch_uid="uzhv_mpa_building")
    post_save.connect(on_contract_save, sender=HousingContract, dispatch_uid="uzhv_mpa_contract")
