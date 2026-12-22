from delayu.services.uzhv_menu_empty import _with_empty_class, reorder_empty_uzhv_menu


def test_empty_class_keeps_existing_menu_class():
    row = _with_empty_class({"url": "uzhv-cases", "menu_li_class": "menu-item--subsystem"})
    assert "menu-item--subsystem" in row["menu_li_class"]
    assert "menu-item--empty" in row["menu_li_class"]


def test_reorder_skips_other_contours():
    menu = [{"menu_header": "АИС УЖВ"}, {"url": "uzhv-cases", "name": "Учёт"}]
    assert reorder_empty_uzhv_menu(menu, type("S", (), {"industry_template": "fuel"})()) == menu
