from django import template

from delayu.services.uzhv_mpa import documents_for_text

register = template.Library()


@register.simple_tag
def mpa_documents(subsystem, *texts):
    if subsystem is None:
        return []
    return documents_for_text(subsystem, *texts)
