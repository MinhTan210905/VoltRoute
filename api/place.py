"""Bản web (Vercel): GET /api/place?q=... trả về các địa điểm khớp với địa chỉ đang nhập."""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from net import get_json, or_none
from places import PlacesDown, find_places, in_vietnam

DAY = "public, s-maxage=86400"


def read_near(query):
    """near=vĩ độ,kinh độ. Sai dạng thì bỏ qua."""
    try:
        lat, lon = map(float, query["near"][0].split(","))
        return (lat, lon) if in_vietnam(lat, lon) else None
    except (KeyError, ValueError):
        return None


def answer(query, fetch=get_json):
    """Trả (mã HTTP, danh sách, cache)."""
    try:
        found = find_places(query.get("q", [""])[0], or_none(fetch), final=query.get("final") == ["1"],
                            near=read_near(query))
    except PlacesDown:
        return 502, [], "no-store"
    return 200, found, DAY if found else "no-store"


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        code, found, cache = answer(parse_qs(urlparse(self.path).query))
        body = json.dumps(found, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
