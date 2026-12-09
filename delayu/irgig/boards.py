"""Доски процессов ИРГИГ по итогам опроса и обменам."""

from django.views.generic import TemplateView

from delayu.irgig.base import ArchSubsystemMixin
from delayu.mixins import PlatformLayoutMixin
from delayu.services.irgig_boards import board


class ArchBoardView(ArchSubsystemMixin, PlatformLayoutMixin, TemplateView):
    template_name = "arch/board.html"
    board_code = ""

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        payload = board(self.get_subsystem(), self.board_code)
        ctx.update(payload)
        ctx["page_title"] = payload["title"]
        return ctx
