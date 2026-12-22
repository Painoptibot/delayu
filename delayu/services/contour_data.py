"""Архив учётных данных одного контура. Соседние подсистемы в него не входят."""
import hashlib
import json

from delayu.models import CaseFile, DocumentFile


def export_contour_data(subsystem) -> dict:
    cases = list(
        CaseFile.objects.filter(subsystem=subsystem)
        .order_by("pk")
        .values("id", "number", "title", "status")
    )
    documents = list(
        DocumentFile.objects.filter(subsystem=subsystem)
        .order_by("pk")
        .values("id", "title", "content_sha256", "version")
    )
    body = {
        "format": "delayu-contour-data",
        "format_version": 1,
        "subsystem": {"code": subsystem.code, "name": subsystem.name},
        "cases": cases,
        "documents": documents,
    }
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
    body["sha256"] = hashlib.sha256(raw).hexdigest()
    return body
