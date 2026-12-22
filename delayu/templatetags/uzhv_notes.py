from django import template

from delayu.services.uzhv_contract_notes import present_contract_notes

register = template.Library()


@register.simple_tag
def contract_note_rows(notes):
    return present_contract_notes(notes)
