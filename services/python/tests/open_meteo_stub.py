"""A local stand-in for the Open-Meteo HTTP API (geocoding and forecast only), so the REAL open-meteo-mcp-server can be tested without the internet.
The MCP server is not modified: it is pointed here with its own documented settings OPEN_METEO_API_URL and OPEN_METEO_GEOCODING_API_URL.
Every request it receives is recorded in `requests`, so a test can prove which upstream calls the model's tool calls really caused."""
from __future__ import annotations
import json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

PLACES = {"cary": {"id": 4459467, "name": "Cary", "latitude": 35.79154, "longitude": -78.78112, "elevation": 119.0, "feature_code": "PPL", "country_code": "US", "admin1": "North Carolina",
                   "timezone": "America/New_York", "population": 174721, "country": "United States"}}


class Stub:
    def __init__(self, *, fail_forecast: bool = False, temp: float = 21.4):
        self.requests: list = []
        self.fail_forecast, self.temp = fail_forecast, temp
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _send(self, code, obj):
                b = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def do_GET(self):
                u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
                stub.requests.append({"path": u.path, "query": q})
                if u.path == "/v1/search":
                    hit = PLACES.get(q.get("name", "").split(",")[0].strip().lower())
                    return self._send(200, {"results": [hit], "generationtime_ms": 0.5} if hit else {"generationtime_ms": 0.4})
                if u.path == "/v1/forecast":
                    if stub.fail_forecast: return self._send(500, {"error": True, "reason": "upstream unavailable"})
                    cur = [v for v in q.get("current", "").split(",") if v] or ["temperature_2m"]
                    vals = {"temperature_2m": stub.temp, "relative_humidity_2m": 63, "apparent_temperature": 21.9, "precipitation": 0.0, "weather_code": 2, "wind_speed_10m": 9.7, "wind_direction_10m": 210}
                    units = {"temperature_2m": "°C", "relative_humidity_2m": "%", "apparent_temperature": "°C", "precipitation": "mm", "weather_code": "wmo code", "wind_speed_10m": "km/h", "wind_direction_10m": "°"}
                    return self._send(200, {"latitude": float(q.get("latitude", 0)), "longitude": float(q.get("longitude", 0)), "generationtime_ms": 0.2, "utc_offset_seconds": -18000, "timezone": "America/New_York",
                                            "timezone_abbreviation": "GMT-5", "elevation": 119.0, "current_units": {"time": "iso8601", "interval": "seconds", **{c: units.get(c, "") for c in cur}},
                                            "current": {"time": "2026-11-14T14:45", "interval": 900, **{c: vals.get(c, 0) for c in cur}}})
                self._send(404, {"error": True, "reason": "not found"})

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self) -> str: return f"http://127.0.0.1:{self.port}"

    def stop(self): self.httpd.shutdown()
