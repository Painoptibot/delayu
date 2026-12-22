from delayu.services.uzhv_map import _in_krasnodar, map_block


def test_map_block_without_coordinates_stays_on_krasnodar():
    class House:
        pk = 1
        latitude = None
        longitude = None

        @property
        def has_coordinates(self):
            return False

    block = map_block([House()], geocode_limit=0)
    assert block["map_points"] == []
    assert "45.035" in block["map_center_json"]


def test_krasnodar_bounds_reject_moscow_and_coast():
    assert _in_krasnodar(45.035, 38.975)
    assert _in_krasnodar(45.154, 38.938)
    assert not _in_krasnodar(55.75, 37.62)
    assert not _in_krasnodar(44.95, 37.30)
