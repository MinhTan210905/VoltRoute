"""Kiểm thử bản web: python -m unittest test_web"""
import os
import re
import unittest
from unittest import mock

import planner
from api import route as web
from test_routing import FakeOsrm

FAKE = FakeOsrm(supported=("motorway",))
BASE = {"start": ["TP. Hồ Chí Minh"], "end": ["Đà Nẵng"], "car": ["VF e34"], "bat": ["80"], "gentle": ["1"]}


def ask(fetch=FAKE, **changes):
    def heights(places):
        return {"results": [{"elevation": 20} for _ in places]}

    def search(grid, tolls, trip):
        return planner.search(grid, tolls, trip, fetch, heights)
    with mock.patch.object(web, "search", search):
        return web.answer({**BASE, **changes})


class WebTest(unittest.TestCase):
    def test_overview(self):
        code, page, cache = web.answer({})
        self.assertEqual((code, cache), (200, web.DAY))
        self.assertIn('"mode":"overview"', page)

    def test_route_is_cached(self):
        code, page, cache = ask(via=["Đà Lạt"])
        self.assertEqual((code, cache), (200, web.DAY))
        self.assertIn('"kind":"waypoint"', page)

    def test_estimate_is_not_cached(self):
        code, page, cache = ask(fetch=lambda url, params: None)
        self.assertEqual((code, cache), (200, "no-store"))
        self.assertIn('"real_road":false', page)

    def test_bad_input(self):
        for bad in ({"start": ["Mặt Trăng"]}, {"bat": ["abc"]}, {"bat": ["500"]}, {"car": ["<b>"]}, {"opt": ["X"]},
                    {"via": ["Đà Lạt"] * 6}):
            self.assertEqual(ask(**bad)[0], 400, bad)
        self.assertEqual(web.answer({"start": ["Hà Nội"]})[0], 400)
        self.assertEqual(ask(end=BASE["start"])[0], 422)

    def test_form_matches_data(self):
        with open(os.path.join(planner.APP_DIR, "public", "index.html"), encoding="utf-8") as f:
            page = f.read()
        options = lambda name: re.findall(r"<option[^>]*>([^<]+)<", re.search(rf'<select name="{name}".*?</select>', page, re.S)[0])
        self.assertEqual(options("start"), list(planner.LOCATIONS))
        self.assertEqual(options("car"), list(planner.VEHICLE_DB))
        self.assertEqual(options("opt"), list(planner.MODES))


if __name__ == "__main__":
    unittest.main()
