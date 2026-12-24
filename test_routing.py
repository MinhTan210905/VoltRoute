"""Chạy: python -m unittest test_routing -v"""
import os
import time
import unittest

import numpy as np

import routing as R

HERE = os.path.dirname(os.path.abspath(__file__))
VF_E34 = {"bat": 42.0, "range": 285, "charge_rate": 60, "consumption": 14.7, "toll_class": 1}
HCM, HN, DN = (10.7769, 106.7009), (21.0285, 105.8542), (16.0544, 108.2022)
DL, NT, CT, SP = (11.9404, 108.4583), (12.2388, 109.1967), (10.0452, 105.7469), (22.3364, 103.8438)
TRIPS = [(HCM, CT, []), (HCM, DL, []), (HCM, NT, []), (HCM, DN, []), (HCM, HN, []), (HN, SP, []), (HCM, DN, [DL])]
MODES = ("TIME", "COST", "DIST", "MIN_CHARGES")
GRID = R.StationGrid(R.load_stations(os.path.join(HERE, "Trạm sạc.json")))


def prefs(mode="TIME", bat=80, safe=20, **more):
    return dict(bat=bat, safe=safe, target=100 if mode == "MIN_CHARGES" else 80, opt=mode,
                health=mode != "MIN_CHARGES", **more)


class FakeOsrm:
    """Máy chủ giả, trả JSON đúng khuôn của OSRM. stretch: đường thật dài hơn ước tính bao nhiêu."""

    def __init__(self, stretch=1.0, supported=("motorway", "toll")):
        self.stretch, self.supported, self.calls = stretch, supported, []

    def __call__(self, url, params):
        self.calls.append(params.get("exclude"))
        if params.get("exclude") and params["exclude"] not in self.supported:
            return {"code": "InvalidValue", "message": "Exclude flag combination is not supported."}
        pts = [tuple(map(float, p.split(",")))[::-1] for p in url.rsplit("/", 1)[1].split(";")]
        line, legs = [], []
        for a, b in zip(pts[:-1], pts[1:]):
            seg = R.block_corridor(GRID, a, b)
            km = 1.3 * self.stretch * sum(float(R.haversine_km(*p, *q)) for p, q in zip(seg[:-1], seg[1:]))
            legs.append({"distance": km * 1000, "duration": km / 65 * 3600})
            line += seg if not line else seg[1:]
        return {"code": "Ok", "routes": [{"geometry": {"coordinates": [[lo, la] for la, lo in line]}, "legs": legs}]}


class RouteTest(unittest.TestCase):
    def check(self, route, veh, p):
        """Tự tính lại pin từng chặng, không dùng số của thuật toán."""
        self.assertIsNotNone(route)
        steps = route["steps"]
        self.assertEqual((steps[0]["kind"], steps[-1]["kind"]), ("start", "end"))
        level = p["bat"]
        for s in steps[1:]:
            self.assertLess(s["arrive"], level + 1e-6)
            flat = s["drive_km"] * veh["consumption"] / veh["bat"]   # đường bằng, chưa tính đèo dốc
            self.assertLessEqual(s["arrive"], level - flat + 1.0)
            self.assertGreaterEqual(s["arrive"], p["safe"] - 0.51)
            level = s.get("charge_to", s["arrive"])
            self.assertLessEqual(level, p["target"] + 1e-6 if s["kind"] == "charge" else 100)

    def test_every_trip_and_mode_keeps_battery_safe(self):
        for a, b, w in TRIPS:
            for mode in MODES:
                with self.subTest(trip=(a, b, w), mode=mode):
                    p = prefs(mode)
                    route = R.find_route(GRID, [], a, b, w, VF_E34, p)
                    self.assertFalse(route["emergency"])
                    self.check(route, VF_E34, p)

    def test_long_trip_is_fast(self):
        start = time.perf_counter()
        R.find_route(GRID, [], HCM, HN, [], VF_E34, prefs())
        self.assertLess(time.perf_counter() - start, 3)

    def test_searches_only_inside_battery_window(self):
        route = R.find_route(GRID, [], HCM, HN, [], VF_E34, prefs(search_from=40))
        charges = [s for s in route["steps"] if s["kind"] == "charge"]
        self.assertTrue(charges)
        for s in charges:
            self.assertLessEqual(s["arrive"], 40.5)

    def test_main_road_without_stations(self):
        """Máy chủ dẫn TP.HCM đi Hà Nội qua Lào, nơi không có trạm nào."""
        laos = [HCM, (13.0, 105.9), (15.1, 105.8), (17.4, 104.8), (18.3, 103.8), (20.0, 103.0), HN]

        class ThroughLaos(FakeOsrm):
            def __call__(self, url, params):
                if url.count(";") > 1:
                    return super().__call__(url, params)
                km = 1.3 * sum(float(R.haversine_km(*p, *q)) for p, q in zip(laos[:-1], laos[1:]))
                return {"code": "Ok", "routes": [{"geometry": {"coordinates": [[lo, la] for la, lo in laos]},
                                                  "legs": [{"distance": km * 1000, "duration": km / 65 * 3600}]}]}
        p = prefs()
        route = R.find_route(GRID, [], HCM, HN, [], VF_E34, p, road=R.make_osrm_road(ThroughLaos(), "http://x"))
        self.check(route, VF_E34, p)
        self.assertTrue(route["real_road"])
        self.assertFalse(route["emergency"])
        for s in route["steps"]:
            if s["kind"] == "charge":
                self.assertGreater(s["charge_min"], 0)

    def test_prefers_coast_over_highlands(self):
        """TP.HCM đi Hà Nội bám ven biển như bản đồ thường dẫn, trừ khi người lái muốn đường ngắn nhất."""
        for road in (None, R.make_osrm_road(FakeOsrm(), "http://x")):
            for a, b in ((HCM, HN), (HN, HCM)):
                p = prefs()
                route = R.find_route(GRID, [], a, b, [], VF_E34, p, road=road)
                self.check(route, VF_E34, p)
                line = np.array([q for part in route["lines"] for q in part])
                south = line[(line[:, 0] > 12.3) & (line[:, 0] < 15.0)]
                self.assertGreater(south[:, 1].min(), 108.6)     # Tây Nguyên nằm phía tây kinh tuyến này
        self.assertEqual(R.along_coast(HCM, DL), [])

    def test_no_charge_when_not_needed(self):
        near = (10.9574, 106.8427)  # Biên Hòa
        self.assertEqual(R.find_route(GRID, [], HCM, near, [], VF_E34, prefs())["charges"], 0)

    def test_min_charges_never_needs_more_stops_than_time(self):
        for a, b, w in TRIPS:
            few, fast = (R.find_route(GRID, [], a, b, w, VF_E34, prefs(m))["charges"] for m in ("MIN_CHARGES", "TIME"))
            self.assertLessEqual(few, fast)

    def test_waypoints_kept_in_order(self):
        route = R.find_route(GRID, [], HCM, HN, [DL, DN], VF_E34, prefs())
        self.assertEqual([(s["lat"], s["lon"]) for s in route["steps"] if s["kind"] == "waypoint"], [DL, DN])

    def test_low_battery_start(self):
        route = R.find_route(GRID, [], HCM, NT, [], VF_E34, prefs(bat=15))
        self.assertEqual(route["steps"][1]["kind"], "charge")
        self.assertGreaterEqual(route["steps"][1]["arrive"], 4.5)
        self.assertGreaterEqual(min(s["arrive"] for s in route["steps"][2:]), 19.5)

    def test_impossible_trip_returns_none(self):
        empty = R.StationGrid([s for s in GRID.stations if s["lat"] < 11.0])
        self.assertIsNone(R.find_route(empty, [], HCM, HN, [], VF_E34, prefs()))


class OsrmTest(unittest.TestCase):
    def test_uses_real_leg_distance(self):
        osrm = FakeOsrm()
        p = prefs()
        route = R.find_route(GRID, [], HCM, DN, [], VF_E34, p, road=R.make_osrm_road(osrm, "http://x"))
        self.assertTrue(route["real_road"])
        self.assertLessEqual(len(osrm.calls), 5)
        RouteTest().check(route, VF_E34, p)
        self.assertAlmostEqual(route["drive_min"], route["km"] / 65 * 60, delta=1)

    def test_replans_when_road_is_longer(self):
        """Đường vòng qua trạm dài hơn dự tính thì phải chừa thêm pin rồi tìm lại."""
        base, longer = FakeOsrm(), FakeOsrm(stretch=1.12)
        first = []

        def fetch(url, params):
            first.append(1)
            return (base if len(first) == 1 else longer)(url, params)
        p = prefs()
        route = R.find_route(GRID, [], HCM, DN, [], VF_E34, p, road=R.make_osrm_road(fetch, "http://x"))
        self.assertGreater(len(first), 2)
        self.assertFalse(route["emergency"])
        RouteTest().check(route, VF_E34, p)

    def test_unsupported_exclude_is_reported(self):
        osrm = FakeOsrm(supported=("motorway",))
        road = R.make_osrm_road(osrm, "http://x", avoid_highway=True, avoid_toll=True)
        self.assertEqual(road([HCM, CT])["not_avoided"], ["toll"])
        self.assertEqual(osrm.calls, ["motorway,toll", "motorway"])
        road([HCM, CT])
        self.assertEqual(osrm.calls[-1], "motorway")

    def test_falls_back_when_offline(self):
        route = R.find_route(GRID, [], HCM, CT, [], VF_E34, prefs(), road=R.make_osrm_road(lambda u, p: None, "http://x"))
        self.assertFalse(route["real_road"])

    def test_elevation_raises_consumption(self):
        high = R.make_elevation(lambda pts: {"results": [{"elevation": 1500} for _ in pts]})
        flat = R.find_route(GRID, [], HCM, NT, [], VF_E34, prefs())
        hill = R.find_route(GRID, [], HCM, NT, [], VF_E34, prefs(), elevation=high)
        self.assertGreater(hill["charge_cost"], flat["charge_cost"])
        self.assertIsNone(R.make_elevation(lambda pts: None)(np.array([10.0]), np.array([106.0])))


class TollTest(unittest.TestCase):
    def test_counts_each_toll_once_and_uses_vehicle_class(self):
        mid = R.block_corridor(GRID, HCM, CT)
        t = {"name": "Trạm A", "lat": mid[len(mid) // 2][0], "lon": mid[len(mid) // 2][1], "p1": 35000, "p2": 52500}
        far = dict(t, name="Trạm xa", lat=20.0, lon=106.0)
        route = R.find_route(GRID, [t, dict(t, name="Trạm A trùng"), far], HCM, CT, [], VF_E34, prefs())
        self.assertEqual((len(route["tolls"]), route["toll_cost"]), (1, 35000))
        big = R.find_route(GRID, [t], HCM, CT, [], dict(VF_E34, toll_class=2), prefs())
        self.assertEqual(big["toll_cost"], 52500)


if __name__ == "__main__":
    unittest.main()
