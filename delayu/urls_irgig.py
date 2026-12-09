"""Маршруты контура архитектуры края: экраны ИРГИГ."""

from django.urls import path

from delayu.irgig.boards import ArchBoardView
from delayu.irgig.calendar import ArchCalendarView
from delayu.irgig.case import ArchCaseView
from delayu.irgig.today import ArchSearchView, ArchTodayView, ArchWeekView
from delayu.irgig.views import (
    ArchContractDetailView,
    ArchContractListView,
    ArchAiChatMessageView,
    ArchAiChatView,
    ArchFgistpIdentifyView,
    ArchFgistpMapView,
    ArchFgistpSchemesView,
    ArchFgistpTileView,
    ArchFgistpViewportView,
    ArchHubView,
)

urlpatterns = [
    path("arch/", ArchHubView.as_view(), name="arch-hub"),
    path("arch/contracts/", ArchContractListView.as_view(), name="arch-contracts"),
    path("arch/contracts/<int:pk>/", ArchCaseView.as_view(), name="arch-contract"),
    path("arch/today/", ArchTodayView.as_view(), name="arch-today"),
    path("arch/week/", ArchWeekView.as_view(), name="arch-week"),
    path("arch/calendar/", ArchCalendarView.as_view(), name="arch-calendar"),
    path("arch/search/", ArchSearchView.as_view(), name="arch-search"),
    path("arch/pzz/", ArchBoardView.as_view(board_code="pzz"), name="arch-pzz"),
    path("arch/notes/", ArchBoardView.as_view(board_code="notes"), name="arch-notes"),
    path("arch/assignments/", ArchBoardView.as_view(board_code="assignments"), name="arch-assignments"),
    path("arch/agencies/", ArchBoardView.as_view(board_code="agencies"), name="arch-agencies"),
    path("arch/municipalities/", ArchBoardView.as_view(board_code="muni"), name="arch-muni"),
    path("arch/smev/", ArchBoardView.as_view(board_code="smev"), name="arch-smev"),
    path("arch/rgis/", ArchBoardView.as_view(board_code="rgis"), name="arch-rgis"),
    path("arch/gisogd/", ArchBoardView.as_view(board_code="gisogd"), name="arch-gisogd"),
    path("arch/ai-chat/", ArchAiChatView.as_view(), name="arch-ai-chat"),
    path("arch/ai-chat/message/", ArchAiChatMessageView.as_view(), name="arch-ai-chat-message"),
    path("arch/fgistp/", ArchFgistpMapView.as_view(), name="arch-fgistp"),
    path("arch/fgistp/viewport/", ArchFgistpViewportView.as_view(), name="arch-fgistp-viewport"),
    path("arch/fgistp/tiles/<int:z>/<int:x>/<int:y>.png", ArchFgistpTileView.as_view(), name="arch-fgistp-tile"),
    path("arch/fgistp/identify/", ArchFgistpIdentifyView.as_view(), name="arch-fgistp-identify"),
    path("arch/fgistp/schemes/", ArchFgistpSchemesView.as_view(), name="arch-fgistp-schemes"),
]
