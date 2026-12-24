"""Chạy: python -m unittest test_routing -v"""
import json
import os
import time
import unittest
from unittest import mock

import numpy as np

import routing as R

HERE = os.path.dirname(os.path.abspath(__file__))
VF_E34 = {"bat": 42.0, "range": 285, "charge_rate": 60, "consumption": 14.7, "toll_class": 1}
HCM, HN, DN = (10.7769, 106.7009), (21.0285, 105.8542), (16.0544, 108.2022)
DL, NT, CT, SP = (11.9404, 108.4583), (12.2388, 109.1967), (10.0452, 105.7469), (22.3364, 103.8438)
TRIPS = [(HCM, CT, []), (HCM, DL, []), (HCM, NT, []), (HCM, DN, []), (HCM, HN, []), (HN, SP, []), (HCM, DN, [DL])]
MODES = ("TIME", "COST", "DIST", "MIN_CHARGES")
LAND = R.Terrain(os.path.join(HERE, "dia_hinh.json"))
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
    def check(self, route, veh, p, slope=False):
        """Tự tính lại pin từng chặng, không dùng số của thuật toán."""
        self.assertIsNotNone(route)
        steps = route["steps"]
        self.assertEqual((steps[0]["kind"], steps[-1]["kind"]), ("start", "end"))
        level = p["bat"]
        for s in steps[1:]:
            self.assertLess(s["arrive"], level + 1e-6)
            if slope:      # có độ cao thì đoạn xuống dốc tốn ít hơn đường bằng
                self.assertGreaterEqual(s["arrive"], p["safe"] - 0.51)
                level = s.get("charge_to", s["arrive"])
                continue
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

    def test_picks_the_better_road(self):
        """Đường núi hay ven biển đều được, miễn là cả chuyến (chạy và sạc) tốt nhất theo chế độ đang chọn."""
        class Speeds(FakeOsrm):
            def __init__(self, coast, highland):
                super().__init__()
                self.coast, self.highland = coast, highland

            def __call__(self, url, params):
                data = super().__call__(url, params)
                pts = np.array(data["routes"][0]["geometry"]["coordinates"])
                line = [(la, lo) for lo, la in pts]
                parts = R.split_line(line, [leg["distance"] / 1000 for leg in data["routes"][0]["legs"]])
                for leg, part in zip(data["routes"][0]["legs"], parts):
                    lat, lon = np.array(part).T
                    hill = ((lat > 11.8) & (lat < 15) & (lon < 108.6)).mean()
                    speed = self.highland * hill + self.coast * (1 - hill)
                    leg["duration"] = leg["distance"] / 1000 / speed * 3600
                return data

        def west(route):
            line = np.array([q for part in route["lines"] for q in part])
            return line[(line[:, 0] > 12.3) & (line[:, 0] < 14.5), 1].min() < 108.5

        for coast, highland, inland in ((75, 40, False), (60, 80, True)):
            for a, b in ((HCM, HN), (HN, HCM), (HCM, DN)):
                p = prefs()
                go = lambda: R.find_route(GRID, [], a, b, [], VF_E34, p, terrain=LAND,
                                          road=R.make_osrm_road(Speeds(coast, highland), "http://x"))
                route = go()
                self.check(route, VF_E34, p, slope=True)
                self.assertEqual(west(route), inland, (coast, highland, a, b))
                # Đi riêng từng trục thì không trục nào nhanh hơn
                for axis in R.AXES:
                    with mock.patch.object(R, "AXES", (axis,)):
                        other = go()
                    self.assertLessEqual(route["drive_min"] + route["charge_min"], other["drive_min"] + other["charge_min"] + 1e-6)
        self.assertEqual([R.along(axis, HCM, DL) for axis in R.AXES], [[], []])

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
        self.assertAlmostEqual(route["drive_min"], route["km"] / 65 * 60 * R.OSRM_SLOWDOWN, delta=1)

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

    def test_mountain_bends_take_longer(self):
        straight = [(12.0 + i * 0.001, 108.0) for i in range(200)]
        bends = [(12.0 + i * 0.001, 108.0 + 0.001 * (i % 2)) for i in range(200)]
        self.assertAlmostEqual(R.curve_minutes(straight, 22, 20), 20, places=6)
        self.assertGreater(R.curve_minutes(bends, 31, 25), 35)


class FakeValhalla:
    """Máy chủ giả, trả JSON đúng khuôn của Valhalla."""

    def __init__(self, working=99, **summary):
        self.working, self.summary, self.asked = working, summary, []

    @staticmethod
    def encode(line):
        out, last = "", (0, 0)
        for q in line:
            now = tuple(round(x * 1e6) for x in q)
            for v in (now[0] - last[0], now[1] - last[1]):
                v = ~(v << 1) if v < 0 else v << 1
                while v >= 32:
                    out += chr((32 | v & 31) + 63)
                    v >>= 5
                out += chr(v + 63)
            last = now
        return out

    def __call__(self, url, params):
        if "json" not in params:
            return FakeOsrm()(url, params)
        ask = json.loads(params["json"])
        self.asked.append(ask)
        if len(ask["locations"]) > 10:
            return {"error_code": 150, "error": "Exceeded max locations: 10"}
        if len(self.asked) > self.working:
            return {"error_code": 442, "error": "No path could be found for input"}
        pts = [(q["lat"], q["lon"]) for q in ask["locations"]]
        legs = []
        for a, b in zip(pts[:-1], pts[1:]):
            line = R.block_corridor(GRID, a, b)
            km = 1.3 * R.track_km(line)
            legs.append({"shape": self.encode(line), "summary": {"length": km, "time": km / 60 * 3600, **self.summary}})
        return {"trip": {"legs": legs}}


class ValhallaTest(unittest.TestCase):
    def test_decodes_shape(self):
        # Chuỗi mẫu trong tài liệu của Google, độ chính xác 5 số lẻ
        line = R.decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", 1e5)
        np.testing.assert_allclose(line, [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)])
        np.testing.assert_allclose(R.decode_polyline(FakeValhalla.encode([HCM, DL, HN])), [HCM, DL, HN])

    def test_uses_server_time(self):
        p = prefs()
        server = FakeValhalla()
        route = R.find_route(GRID, [], HCM, HN, [], VF_E34, p, road=R.make_valhalla_road(server, "http://x"))
        RouteTest().check(route, VF_E34, p)
        self.assertAlmostEqual(route["drive_min"], route["km"], delta=1)
        self.assertLessEqual(len(server.asked), 12)

    def test_many_points_are_split(self):
        server = FakeValhalla()
        pts = [(10.8 + i * 0.05, 106.7) for i in range(43)]
        self.assertEqual(len(R.make_valhalla_road(server, "http://x")(pts)["legs"]), 42)
        self.assertEqual([len(a["locations"]) for a in server.asked], [10, 10, 10, 10, 7])

    def test_avoiding(self):
        server = FakeValhalla(has_highway=False, has_toll=True)
        got = R.make_valhalla_road(server, "http://x", avoid_highway=True, avoid_toll=True)([HCM, CT])
        self.assertEqual(got["not_avoided"], ["toll"])
        options = server.asked[0]["costing_options"]["auto"]
        self.assertEqual((options["use_highways"], options["use_tolls"]), (0, 0))

    def test_backup_server(self):
        for working in (0, 2):
            server = FakeValhalla(working=working)
            road = R.first_working(R.make_valhalla_road(server, "http://x"), R.make_osrm_road(server, "http://x"))
            p = prefs()
            route = R.find_route(GRID, [], HCM, DN, [], VF_E34, p, road=road)
            RouteTest().check(route, VF_E34, p)
            self.assertTrue(route["rough_time"])
            self.assertEqual(len(server.asked), working + 1)      # hỏng rồi thì không hỏi lại nữa

    def test_known_axis_is_not_asked_again(self):
        coast = [[HCM, *R.AXES[0], HN]]
        self.assertTrue(R.follows(coast, [list(R.AXES[0])]))
        self.assertFalse(R.follows(coast, [list(R.AXES[1])]))


class TerrainTest(unittest.TestCase):
    def test_heights(self):
        for name, place, metres in (("TP.HCM", HCM, 5), ("Hà Nội", HN, 8), ("Đà Lạt", DL, 1500), ("Pleiku", (13.98, 108.0), 760),
                                    ("Buôn Ma Thuột", (12.68, 108.04), 480), ("Sa Pa", SP, 1550)):
            self.assertAlmostEqual(float(LAND.height(*place)), metres, delta=200, msg=name)

    def test_only_climbing_costs_more(self):
        km = np.arange(0.0, 101.0)
        used = lambda h: float((R.slope_factors(np.asarray(h, float), km, VF_E34)[1:]).sum())
        self.assertAlmostEqual(used(np.full(101, 5)), 100)
        self.assertAlmostEqual(used(np.full(101, 800)), 100)                       # cao nguyên bằng phẳng
        up, down = used(np.linspace(0, 1500, 101)), used(np.linspace(1500, 0, 101))
        self.assertGreater(up, 140)
        self.assertLess(down, 100)
        self.assertGreater(up + down, 200)                                          # lên rồi xuống vẫn lỗ

    def test_borders(self):
        self.assertTrue(LAND.abroad([17.97, 11.56, 15.12, 22.8], [102.6, 104.92, 105.8, 108.3]).all())
        self.assertEqual(int(LAND.abroad(GRID.lat, GRID.lon).sum()), 0)

    def test_big_battery_does_not_cut_through_laos(self):
        laos = [HCM, (13.0, 105.9), (15.1, 105.8), (17.4, 104.8), (18.3, 103.8), (20.0, 103.0), HN]

        class Laos(FakeOsrm):
            def __call__(self, url, params):
                if url.count(";") > 1:
                    return super().__call__(url, params)
                return {"code": "Ok", "routes": [{"geometry": {"coordinates": [[lo, la] for la, lo in laos]},
                                                  "legs": [{"distance": 1493e3, "duration": 68382}]}]}
        huge = dict(VF_E34, bat=420.0)
        route = R.find_route(GRID, [], HCM, HN, [], huge, prefs(bat=100), road=R.make_osrm_road(Laos(), "http://x"), terrain=LAND)
        self.assertFalse(route["abroad"])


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
