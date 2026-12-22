from django.contrib.auth.models import AnonymousUser
from django.core.paginator import Paginator
from django.template import RequestContext, Template
from django.test import RequestFactory

from delayu.templatetags.query_utils import pagination_plan
from delayu.uzhv.citizens import CITIZEN_PAGE_SIZES, UzhvCitizensListView


def test_citizen_page_size_accepts_only_listed_values():
    factory = RequestFactory()
    view = UzhvCitizensListView()
    view.request = factory.get("/uzhv/citizens/", {"per_page": "150"})
    assert view.get_paginate_by(None) == 150
    view.request = factory.get("/uzhv/citizens/", {"per_page": "25"})
    assert view.get_paginate_by(None) == 20
    view.request = factory.get("/uzhv/citizens/")
    assert view.get_paginate_by(None) == 20
    assert CITIZEN_PAGE_SIZES == (10, 20, 50, 100, 150)


def test_pagination_plan_reaches_several_pages_ahead():
    page = Paginator(range(1000), 10).page(15)
    plan = pagination_plan(page)
    numbers = [item["number"] for item in plan["pages"] if item["kind"] == "page"]
    assert numbers[:1] == [1]
    assert 12 in numbers and 15 in numbers and 18 in numbers
    assert numbers[-1] == 100
    assert {"label": "−10", "number": 5, "forward": False} in plan["jumps"]
    assert {"label": "+10", "number": 25, "forward": True} in plan["jumps"]


def test_pagination_template_offers_page_size_and_leap():
    request = RequestFactory().get("/uzhv/citizens/?page=15&q=ivanov")
    request.user = AnonymousUser()
    page = Paginator(range(1000), 10).page(15)
    html = Template('{% include "platform/uzhv/_pagination.html" %}').render(
        RequestContext(
            request,
            {
                "page_obj": page,
                "page_size_options": CITIZEN_PAGE_SIZES,
                "page_size": 10,
            },
        )
    )
    assert 'id="uzhvPageSize"' in html
    assert ">150<" in html
    assert ">+10<" in html
    assert "page=25" in html
    assert "q=" in html
    assert 'value="150"' in html
    assert "selected" in html
