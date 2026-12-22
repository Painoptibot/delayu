"""Правки связанных домов и помещений копятся до возврата в САУМИ."""
from __future__ import annotations

import logging

from django.db.models.signals import post_save, pre_save

from delayu.services.uzhv_saumi import BUILDING_FIELDS, PREMISE_FIELDS

logger = logging.getLogger("delayu.uzhv.saumi")


def _before_building(sender, instance, **kwargs):
    from delayu.services.uzhv_saumi import remember_before

    try:
        remember_before(instance, BUILDING_FIELDS)
    except Exception:
        logger.exception("saumi before building")
        instance._saumi_before = None


def _after_building(sender, instance, **kwargs):
    from delayu.models_uzhv import UzhvSaumiLink
    from delayu.services.uzhv_saumi import record_change

    try:
        record_change(instance, BUILDING_FIELDS, kind=UzhvSaumiLink.Kind.BUILDING)
    except Exception:
        logger.exception("saumi after building")


def _before_premise(sender, instance, **kwargs):
    from delayu.services.uzhv_saumi import remember_before

    try:
        remember_before(instance, PREMISE_FIELDS)
    except Exception:
        logger.exception("saumi before premise")
        instance._saumi_before = None


def _after_premise(sender, instance, **kwargs):
    from delayu.models_uzhv import UzhvSaumiLink
    from delayu.services.uzhv_saumi import record_change

    try:
        record_change(instance, PREMISE_FIELDS, kind=UzhvSaumiLink.Kind.PREMISE)
    except Exception:
        logger.exception("saumi after premise")


def connect() -> None:
    from delayu.models import MunicipalBuilding, MunicipalPremise

    pre_save.connect(_before_building, sender=MunicipalBuilding, dispatch_uid="uzhv_saumi_building_before")
    post_save.connect(_after_building, sender=MunicipalBuilding, dispatch_uid="uzhv_saumi_building_after")
    pre_save.connect(_before_premise, sender=MunicipalPremise, dispatch_uid="uzhv_saumi_premise_before")
    post_save.connect(_after_premise, sender=MunicipalPremise, dispatch_uid="uzhv_saumi_premise_after")
