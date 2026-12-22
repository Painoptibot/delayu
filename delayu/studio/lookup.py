from delayu.studio.common import *  # noqa: F401, F403

class RegistryLookupApiView(ModulePermissionMixin, View):
    """API для lookup-полей: список записей и данные для автозаполнения."""

    module_code = "M23"

    def get(self, request):
        m = _ctx_membership(self)
        registry_code = request.GET.get("registry", "").strip()
        if not registry_code:
            return JsonResponse({"ok": False, "error": "registry required"}, status=400)
        from delayu.services.registry_lookup import registry_choices, registry_record_payload

        record_id = request.GET.get("id", "").strip()
        if record_id.isdigit():
            payload = registry_record_payload(m.subsystem, registry_code, int(record_id))
            if payload is None:
                return JsonResponse({"ok": False, "error": "not found"}, status=404)
            return JsonResponse({"ok": True, "record": payload})
        label_field = request.GET.get("label_field", "name").strip() or "name"
        items = registry_choices(m.subsystem, registry_code, label_field=label_field)
        return JsonResponse({"ok": True, "items": items})
