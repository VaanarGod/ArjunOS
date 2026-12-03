"""Built-in usage guides ("skills") for well-known MCP servers. They are written by ArjunOS, not by the server, and are shown to the model
next to the server's own guidance, so small models know which tools to chain and that they must answer in words afterwards."""
from __future__ import annotations
import json, re

OPEN_METEO = (
    "ArjunOS guide for weather (open-meteo): for any question about weather, temperature, rain, wind or a forecast, use these tools, not web search. "
    "1) Call `geocoding` with the place name (for example {\"name\": \"Cary\"}) and take latitude and longitude from the first result. "
    "If the user named no place, use the location from what you know about them; if you know none, ask which city instead of guessing. "
    "2) Call `weather_forecast` with that latitude and longitude (ask for current conditions and today's daily high, low and rain chance; "
    "add \"timezone\": \"auto\"). 3) Then STOP calling tools and answer in two or three plain sentences: the place, the temperature now, "
    "the conditions in words (weather code 0 clear, 1-3 partly cloudy, 45-48 fog, 51-67 rain or drizzle, 71-77 snow, 80-82 showers, 95-99 thunderstorm), "
    "today's high and low, and the chance of rain. Use °C unless the user prefers °F. Never end without this answer."
)

_GUIDES = [(("open-meteo", "openmeteo", "open_meteo"), OPEN_METEO)]


def guide_for(name: str, cfg: dict | None) -> str:
    """The built-in guide for a server, matched on its name, command, arguments or URL; "" when there is none."""
    hay = " ".join([name or "", str((cfg or {}).get("command", "")), *map(str, (cfg or {}).get("args", []) or []), str((cfg or {}).get("url", ""))]).lower()
    return next((text for keys, text in _GUIDES if any(k in hay for k in keys)), "")


# ---------------------------------------------------------------- open-meteo: fill in what small models get wrong, and turn the answer into plain lines
_WMO = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
        56: "freezing drizzle", 57: "freezing drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow",
        73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers", 82: "heavy showers", 85: "snow showers", 86: "heavy snow showers",
        95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail"}
_CURRENT = ["temperature_2m", "apparent_temperature", "weather_code", "wind_speed_10m", "precipitation"]
_DAILY = ["weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_probability_max"]


def _is_open_meteo(server: str, cfg: dict | None) -> bool:
    return bool(guide_for(server, cfg)) and guide_for(server, cfg) is OPEN_METEO


def _num(v):
    try: return float(v)
    except (TypeError, ValueError): return None


_US_STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut",
              "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
              "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
              "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
              "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
              "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
              "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
              "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming"}


def _split_place(args: dict, memo: dict) -> dict:
    """Open-Meteo's lookup only knows bare place names: "Cary NC", "Cary, North Carolina" or "Paris, France" become the name
    "Cary" plus a region that picks the right result among several (shape_result)."""
    name = str(args.get("name") or "").strip()
    region = ""
    if "," in name: name, region = (x.strip() for x in name.split(",", 1))
    else:
        m = re.match(r"^(.*\S)\s+([A-Za-z]{2})$", name)
        if m and m.group(2).upper() in _US_STATES: name, region = m.group(1), m.group(2)
        else:
            for full in sorted(_US_STATES.values(), key=len, reverse=True):
                if name.lower().endswith(" " + full.lower()) and len(name) > len(full) + 1:
                    name, region = name[:-len(full)].strip(), full; break
    if not region or len(name) < 2: return args
    memo["region"] = region
    a = dict(args); a["name"] = name; a["count"] = max(int(_num(a.get("count")) or 0), 10)
    return a


def _matches_region(r: dict, region: str) -> bool:
    want = region.strip().lower(); full = _US_STATES.get(region.strip().upper(), "").lower()
    have = [str(r.get(k) or "").lower() for k in ("admin1", "admin2", "country", "country_code")]
    return any(h and (h == want or (full and h == full)) for h in have)


def prepare_args(server: str, cfg: dict | None, tool: str, args: dict, memo: dict) -> dict:
    """Before validation: for the weather forecast, take the coordinates from this reply's place lookup when the model left them out
    (or wrote them as text), and always ask for the few fields a plain answer needs, in the place's own time zone."""
    if not _is_open_meteo(server, cfg) or not isinstance(args, dict): return args
    if tool == "geocoding": return _split_place(args, memo)
    if tool != "weather_forecast": return args
    a = dict(args)
    for k in ("latitude", "longitude"):
        n = _num(a.get(k))
        if n is None and memo.get("place"): n = memo["place"][k]
        if n is None: a.pop(k, None)
        else: a[k] = n
    for k, want in (("current", _CURRENT), ("daily", _DAILY)):                       # what the model asked for, plus what a plain answer needs
        have = a.get(k) if isinstance(a.get(k), list) else []
        a[k] = have + [x for x in want if x not in have]
    a.setdefault("timezone", "auto")
    if "start_date" not in a and "end_date" not in a: a.setdefault("forecast_days", 3)
    return a


def _json_in(text: str):
    s = text.find("{")
    if s < 0: return None
    try: return json.loads(text[s:text.rfind("}") + 1])
    except ValueError: return None


def shape_result(server: str, cfg: dict | None, tool: str, args: dict, text: str, memo: dict) -> str:
    """After a successful call: remember the place a lookup found; turn a forecast into short labelled lines with real dates and weekdays."""
    if not _is_open_meteo(server, cfg): return text
    data = _json_in(text)
    if tool == "geocoding":
        res = (data or {}).get("results") if isinstance(data, dict) else None
        if isinstance(res, list) and res and memo.get("region"):                       # "Cary NC": the Cary in North Carolina
            res = [r for r in res if isinstance(r, dict) and _matches_region(r, memo["region"])]
        if isinstance(res, list) and res and isinstance(res[0], dict) and _num(res[0].get("latitude")) is not None:
            r = res[0]
            memo["place"] = {"latitude": _num(r["latitude"]), "longitude": _num(r.get("longitude")),
                             "name": ", ".join(str(x) for x in (r.get("name"), r.get("admin1"), r.get("country")) if x)}
        return text
    if tool != "weather_forecast" or not isinstance(data, dict) or not isinstance(data.get("daily"), dict): return text
    import datetime as dt
    c_to_f = lambda c: round(c * 9 / 5 + 32)
    temp = lambda c: f"{round(c)}°C ({c_to_f(c)}°F)" if isinstance(c, (int, float)) else "unknown"
    place = (memo.get("place") or {}).get("name") or f"{data.get('latitude')}, {data.get('longitude')}"
    lines = [f"Weather for {place} (local time zone {data.get('timezone', 'unknown')}). Use these lines as they are; do not change the dates or numbers."]
    cur = data.get("current") or {}
    if cur:
        lines.append(f"Now: {temp(cur.get('temperature_2m'))}, feels like {temp(cur.get('apparent_temperature'))}, {_WMO.get(cur.get('weather_code'), 'conditions unknown')}, "
                     f"wind {cur.get('wind_speed_10m', '?')} km/h.")
    d = data["daily"]; days = d.get("time") or []
    for i, day in enumerate(days[:3]):
        try: date = dt.date.fromisoformat(str(day))
        except ValueError: continue
        label = ("Today", "Tomorrow", "Day after tomorrow")[i] if i < 3 else ""
        pick = lambda k: (d.get(k) or [None] * len(days))[i] if i < len(d.get(k) or []) else None
        rain = pick("precipitation_probability_max")
        lines.append(f"{label}, {date.strftime('%A %-d %B %Y')}: {_WMO.get(pick('weather_code'), 'conditions unknown')}, high {temp(pick('temperature_2m_max'))}, "
                     f"low {temp(pick('temperature_2m_min'))}" + (f", {round(rain)}% chance of rain." if isinstance(rain, (int, float)) else "."))
    return "\n".join(lines)
