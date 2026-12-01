"""WhatsApp only connects while ArjunOS scans for knowledge (unless "stay connected" is on); built-in MCP guides."""
import asyncio
from jarvis_bridge.studio.whatsapp import WhatsAppGateway
from jarvis_bridge.mcp.guides import guide_for


class Fake(WhatsAppGateway):
    """The real gateway with the node process replaced by a flag."""
    def __init__(self, root):
        super().__init__(root, respond=None); self.starts = []
        self.cfg.update(lambda d: d.update(enabled=True, consented=True))
    @property
    def installed(self): return True
    async def start(self, reason="user"):
        if reason == "user": self._linger(self.PAIR_WINDOW)
        if self.proc is None: self.proc = object(); self.starts.append(reason)
    async def stop(self):
        if self._stop_timer is not None: self._stop_timer.cancel(); self._stop_timer = None
        self.proc = None


async def test_the_bridge_runs_during_a_scan_and_stops_after_a_short_grace(tmp_path):
    gw = Fake(tmp_path); gw.SCAN_GRACE = 0.05
    await gw.begin_scan(); assert gw.proc is not None and gw.starts == ["scan"]
    await asyncio.sleep(0.1); assert gw.proc is not None                   # never stopped while the scan runs
    await gw.end_scan(); await asyncio.sleep(0.15)
    assert gw.proc is None


async def test_always_on_is_never_stopped_by_a_timer(tmp_path):
    gw = Fake(tmp_path); gw.SCAN_GRACE = 0.05; gw.configure(always_on=True)
    await gw.begin_scan(); await gw.end_scan(); await asyncio.sleep(0.15)
    assert gw.proc is not None and gw.settings()["always_on"]


async def test_switching_it_on_in_settings_keeps_it_up_for_pairing_then_stops(tmp_path):
    gw = Fake(tmp_path); gw.PAIR_WINDOW = 0.05
    await gw.start(); assert gw.proc is not None
    await asyncio.sleep(0.15); assert gw.proc is None


def test_open_meteo_gets_the_built_in_weather_guide():
    g = guide_for("weather", {"command": "npx", "args": ["-y", "open-meteo-mcp-server"]})
    assert "`geocoding`" in g and "`weather_forecast`" in g and "not web search" in g
    assert guide_for("files", {"command": "npx", "args": ["@modelcontextprotocol/server-filesystem"]}) == ""


def test_open_meteo_forecast_gets_coordinates_from_the_lookup_and_a_plain_dated_answer():
    from jarvis_bridge.mcp.guides import prepare_args, shape_result
    cfg = {"command": "npx", "args": ["-y", "open-meteo-mcp-server"]}; memo = {}
    geo = '{"results": [{"name": "Raleigh", "admin1": "North Carolina", "country": "United States", "latitude": 35.78, "longitude": -78.64}]}'
    shape_result("open-meteo", cfg, "geocoding", {"name": "Raleigh"}, geo, memo)
    a = prepare_args("open-meteo", cfg, "weather_forecast", {"location": "Raleigh", "hourly": ["temperature_2m"]}, memo)
    assert a["latitude"] == 35.78 and a["longitude"] == -78.64 and a["current"][0] == "temperature_2m" and a["timezone"] == "auto" and a["forecast_days"] == 3
    assert prepare_args("open-meteo", cfg, "weather_forecast", {"latitude": "35.1", "longitude": "-78"}, {})["latitude"] == 35.1
    fc = ('{"latitude": 35.78, "longitude": -78.64, "timezone": "America/New_York", "current": {"temperature_2m": 10.2, "apparent_temperature": 8, "weather_code": 61, '
          '"wind_speed_10m": 12}, "daily": {"time": ["2026-11-30", "2026-12-01", "2026-12-02"], "weather_code": [61, 3, 0], "temperature_2m_max": [18, 12.4, 9], '
          '"temperature_2m_min": [7, 3, -1], "precipitation_probability_max": [80, 20, 0]}}')
    out = shape_result("open-meteo", cfg, "weather_forecast", a, fc, memo)
    assert "Raleigh, North Carolina" in out and "Today, Monday 30 November 2026: light rain, high 18°C (64°F), low 7°C (45°F), 80% chance of rain." in out
    assert "Tomorrow, Tuesday 1 December 2026: overcast" in out and "Now: 10°C (50°F)" in out
    assert shape_result("files", {"command": "x"}, "weather_forecast", {}, fc, {}) == fc
