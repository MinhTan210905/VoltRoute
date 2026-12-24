"""Kiểm thử bản web: python -m unittest test_web"""
import json
import os
import re
import unittest
from unittest import mock

import planner
import places
from api import place as web_place
from api import route as web
from test_routing import FakeOsrm, FakeValhalla

FAKE = FakeOsrm(supported=("motorway",))
BASE = {"start": ["TP. Hồ Chí Minh"], "end": ["Đà Nẵng"], "car": ["VF e34"], "bat": ["80"], "gentle": ["1"]}


def ask(fetch=FAKE, **changes):
    def search(grid, tolls, trip):
        return planner.search(grid, tolls, trip, fetch)
    with mock.patch.object(web, "search", search):
        return web.answer({**BASE, **changes})


class WebTest(unittest.TestCase):
    def test_overview(self):
        code, page, cache = web.answer({})
        self.assertEqual((code, cache), (200, web.DAY))
        self.assertIn('"mode":"overview"', page)

    def test_route_is_cached(self):
        code, page, cache = ask(fetch=FakeValhalla(), via=["Đà Lạt"])
        self.assertEqual((code, cache), (200, web.DAY))
        self.assertIn('"kind":"waypoint"', page)

    def test_estimate_is_not_cached(self):
        code, page, cache = ask(fetch=lambda url, params: None)
        self.assertEqual((code, cache), (200, "no-store"))
        self.assertIn('"real_road":false', page)
        code, page, cache = ask()          # chỉ còn máy chủ dự phòng trả lời
        self.assertEqual((code, cache), (200, "no-store"))
        self.assertIn("máy chủ dự phòng", page)

    def test_bad_input(self):
        for bad in ({"start": ["Mặt Trăng"]}, {"bat": ["abc"]}, {"bat": ["500"]}, {"car": ["<b>"]}, {"opt": ["X"]},
                    {"via": ["Đà Lạt"] * 6}):
            self.assertEqual(ask(**bad)[0], 400, bad)
        self.assertEqual(web.answer({"start": ["Hà Nội"]})[0], 400)
        self.assertEqual(ask(end=BASE["start"])[0], 422)

    def test_any_address(self):
        """Địa chỉ tự nhập đi kèm tọa độ, tên không chèn được thẻ HTML vào trang."""
        code, page, _ = ask(start=["<img src=x>@10.7612,106.6821"], end=["Bến xe Đà Lạt@11.9265,108.4456"])
        self.assertEqual(code, 200)
        self.assertNotIn("<img", page)
        self.assertIn("Bến xe Đà Lạt", page)
        self.assertEqual(ask(start=["A@10.7612,106.6821"], end=["B@10.7613,106.6822"])[0], 422)
        self.assertEqual(ask(start=["A@10.7612,106.6821"], end=["B@10.7999,106.7100"])[0], 200)
        for bad in ("Paris@48.85,2.35", "@10.7,106.6", "A@nan,106", "A@10.7", "x" * 300 + "@10.7,106.6"):
            self.assertEqual(ask(start=[bad])[0], 400, bad)

    def test_form_matches_data(self):
        with open(os.path.join(planner.APP_DIR, "public", "index.html"), encoding="utf-8") as f:
            page = f.read()
        options = lambda name: re.findall(r"<option[^>]*>([^<]+)<", re.search(rf'<select name="{name}".*?</select>', page, re.S)[0])
        self.assertEqual(json.loads(re.search(r"const PLACES = (\[.*?\]);", page, re.S)[1]), list(planner.LOCATIONS))
        self.assertEqual(options("car"), list(planner.VEHICLE_DB))
        self.assertEqual(options("opt"), list(planner.MODES))


PHOTON = {"features": [
    {"geometry": {"coordinates": [106.6821, 10.7612]}, "properties": {"housenumber": "280", "street": "An Dương Vương",
     "district": "Phường Chợ Quán", "city": "Thành phố Hồ Chí Minh", "countrycode": "VN"}},
    {"geometry": {"coordinates": [104.9, 11.5]}, "properties": {"name": "Phnom Penh", "countrycode": "KH"}}]}
NOMINATIM = [{"display_name": "280, An Dương Vương, Phường Chợ Quán, Thành phố Hồ Chí Minh, 72711, Việt Nam", "lat": "10.7612", "lon": "106.6821"}]


class PlaceTest(unittest.TestCase):
    def test_suggestions(self):
        code, found, cache = web_place.answer({"q": ["280 an dương vương"]}, lambda url, params: PHOTON)
        self.assertEqual((code, cache), (200, web_place.DAY))
        self.assertEqual(found, [{"name": "280 An Dương Vương", "detail": "Phường Chợ Quán, Thành phố Hồ Chí Minh",
                                  "lat": 10.7612, "lon": 106.6821}])

    def test_second_source_only_when_done_typing(self):
        asked = []

        def fetch(url, params):
            asked.append(url)
            return {"features": []} if url == places.PHOTON_URL else NOMINATIM
        self.assertEqual(places.find_places("280 an dương vương", fetch), [])
        self.assertEqual(asked, [places.PHOTON_URL])
        self.assertEqual(places.find_places("280 an dương vương", fetch, final=True)[0]["name"], "280 An Dương Vương")

    def test_servers_down(self):
        for reply in (None, {"message": "lỗi"}):
            self.assertEqual(web_place.answer({"q": ["chợ bến thành"], "final": ["1"]}, lambda url, params: reply)[0], 502)

    def test_coordinates_and_google_maps_links(self):
        no_network = mock.Mock(side_effect=AssertionError)
        for text in ("10.7612, 106.6821", "(10.7612,106.6821)", "https://www.google.com/maps?q=10.7612,106.6821",
                     "https://www.google.com/maps/@10.7612,106.6821,17z"):
            spot = places.find_places(text, no_network)[0]
            self.assertEqual((spot["lat"], spot["lon"]), (10.7612, 106.6821), text)
        link = "https://www.google.com/maps/place/Ch%E1%BB%A3+B%E1%BA%BFn+Th%C3%A0nh/@10.7,106.6,17z/data=!3m1!8m2!3d10.7725!4d106.698"
        self.assertEqual(places.find_places(link, no_network)[0], {"name": "Chợ Bến Thành", "detail": "10.77250, 106.69800",
                                                                 "lat": 10.7725, "lon": 106.698})


if __name__ == "__main__":
    unittest.main()
