"""Маршруты кабинета оператора топливного пропуска."""

from django.urls import path

from delayu import views_fuel_operator

urlpatterns = [
    path("fuel/", views_fuel_operator.FuelOperatorHubView.as_view(), name="fuel-operator-hub"),
    path("fuel/dashboard/", views_fuel_operator.FuelOperatorDashboardView.as_view(), name="fuel-operator-dashboard"),
    path(
        "fuel/dashboard/metrics.json",
        views_fuel_operator.FuelOperatorMetricsApiView.as_view(),
        name="fuel-operator-metrics-api",
    ),
    path("fuel/leadership/", views_fuel_operator.FuelOperatorLeadershipView.as_view(), name="fuel-operator-leadership"),
    path("fuel/applications/", views_fuel_operator.FuelOperatorApplicationsView.as_view(), name="fuel-operator-applications"),
    path(
        "fuel/applications/<int:pk>/approve/",
        views_fuel_operator.FuelOperatorApproveView.as_view(),
        name="fuel-operator-approve",
    ),
    path(
        "fuel/applications/<int:pk>/reject/",
        views_fuel_operator.FuelOperatorRejectView.as_view(),
        name="fuel-operator-reject",
    ),
    path("fuel/azs/", views_fuel_operator.FuelOperatorAzsView.as_view(), name="fuel-operator-azs"),
    path("fuel/azs/create/", views_fuel_operator.FuelOperatorAzsCreateView.as_view(), name="fuel-operator-azs-create"),
    path("fuel/azs/<int:pk>/edit/", views_fuel_operator.FuelOperatorAzsEditView.as_view(), name="fuel-operator-azs-edit"),
    path("fuel/azs/<int:pk>/archive/", views_fuel_operator.FuelOperatorAzsArchiveView.as_view(), name="fuel-operator-azs-archive"),
    path(
        "fuel/azs/<int:pk>/portal-block/",
        views_fuel_operator.FuelOperatorAzsPortalBlockView.as_view(),
        name="fuel-operator-azs-portal-block",
    ),
    path("fuel/azs/<int:pk>/toggle/", views_fuel_operator.FuelOperatorAzsToggleView.as_view(), name="fuel-operator-azs-toggle"),
    path("fuel/operator/live.json", views_fuel_operator.FuelOperatorLiveApiView.as_view(), name="fuel-operator-live-api"),
    path("fuel/blacklist/", views_fuel_operator.FuelOperatorBlacklistView.as_view(), name="fuel-operator-blacklist"),
    path(
        "fuel/blacklist/<int:pk>/deactivate/",
        views_fuel_operator.FuelOperatorBlacklistDeactivateView.as_view(),
        name="fuel-operator-blacklist-deactivate",
    ),
    path("fuel/logs/operations/", views_fuel_operator.FuelOperatorLogsOperationsView.as_view(), name="fuel-operator-logs-ops"),
    path("fuel/logs/citizen/", views_fuel_operator.FuelOperatorLogsCitizenView.as_view(), name="fuel-operator-logs-citizen"),
    path("fuel/support/", views_fuel_operator.FuelOperatorSupportView.as_view(), name="fuel-operator-support"),
    path("fuel/support/<int:pk>/", views_fuel_operator.FuelOperatorSupportDetailView.as_view(), name="fuel-operator-support-detail"),
    path("fuel/settings/", views_fuel_operator.FuelOperatorSettingsView.as_view(), name="fuel-operator-settings"),
    path("fuel/demo/", views_fuel_operator.FuelOperatorDemoView.as_view(), name="fuel-operator-demo"),
    path("fuel/security/", views_fuel_operator.FuelOperatorSecurityView.as_view(), name="fuel-operator-security"),
    path("fuel/parity/", views_fuel_operator.FuelOperatorParityView.as_view(), name="fuel-operator-parity"),
    path("fuel/reports/", views_fuel_operator.FuelOperatorReportsView.as_view(), name="fuel-operator-reports"),
]
