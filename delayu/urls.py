"""Маршруты платформы «ДелаЮ».

Контуры лежат в отдельных модулях. Пути и имена маршрутов совпадают
с прежним общим списком, порядок разрешения тот же.
"""

from delayu.urls_fuel import urlpatterns as fuel_urlpatterns
from delayu.urls_invest import urlpatterns as invest_urlpatterns
from delayu.urls_platform import urlpatterns as platform_urlpatterns
from delayu.urls_platform import urlpatterns_tail as platform_tail_urlpatterns
from delayu.urls_irgig import urlpatterns as irgig_urlpatterns
from delayu.urls_property import urlpatterns as property_urlpatterns
from delayu.urls_service import urlpatterns as service_urlpatterns
from delayu.urls_studio import urlpatterns as studio_urlpatterns
from delayu.urls_uzhv import urlpatterns as uzhv_urlpatterns
from delayu.urls_uzhv import urlpatterns_head as uzhv_head_urlpatterns

urlpatterns = [
    *platform_urlpatterns,
    *studio_urlpatterns,
    *platform_tail_urlpatterns,
    *uzhv_head_urlpatterns,
    *invest_urlpatterns,
    *service_urlpatterns,
    *uzhv_urlpatterns,
    *fuel_urlpatterns,
    *property_urlpatterns,
    *irgig_urlpatterns,
]
