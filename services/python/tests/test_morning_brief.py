"""Morning brief: calendar, reminders, unread mail and weather laid out without a model, emailed only to the user's own address."""
from datetime import datetime
from types import SimpleNamespace
from jarvis_bridge.routines.morning import MorningBrief
from jarvis_bridge.routines.store import Routine
from jarvis_bridge.tools.apple import AppleError
from mockservers import serve, fake_ollama

NOW = datetime(2026, 12, 2, 7, 0)


AGENDA = {"day": "2026-12-02",
          "events": [{"title": "Holiday", "start": "2026-12-02T00:00", "end": "2026-12-03T00:00", "all_day": True, "location": "", "calendar": "Home"},
                     {"title": "Standup", "start": "2026-12-02T09:30", "end": "2026-12-02T09:45", "all_day": False, "location": "Zoom", "calendar": "Work"}],
          "reminders": [{"title": "Call mum", "due": "2026-12-02T18:30", "list": "Personal"}, {"title": "Pay rent", "due": "2026-11-30T09:00", "list": "Home"}]}


class FakeMailbox:
    def __init__(self, configured=True):
        self._c = configured; self.config = {"from_address": "Me <me@example.com>", "username": "me"}; self.sent = []
    @property
    def configured(self): return self._c
    def list(self, limit=40):
        return [{"unread": True, "from_name": "Ana", "subject": "Lunch?"}, {"unread": False, "from_name": "Bob", "subject": "old"},
                {"unread": True, "from_email": "x@y.z", "subject": ""}]
    def send(self, **kw): self.sent.append(kw); return {"sent": True}


class FakeMCP:
    def __init__(self, trusted=True):
        self._state = {"trusted": ["meteo/geocoding", "meteo/weather_forecast"] if trusted else []}; self.calls = []
    def list_entries(self): return [SimpleNamespace(name="meteo", config={"command": "npx", "args": ["open-meteo-mcp-server"]}, enabled=True)]
    def prepare_args(self, s, tool, args, memo):
        return {**args, "latitude": 1.0, "longitude": 2.0} if tool == "weather_forecast" and memo.get("place") else args
    async def call_ex(self, q, args, emit):
        self.calls.append(q); return SimpleNamespace(ok=True, text="{}")
    def shape_result(self, s, tool, args, text, memo):
        if tool == "geocoding": memo["place"] = {"latitude": 1.0, "longitude": 2.0, "name": "Cary"}; return text
        return "Weather for Cary.\nNow: 3°C (37°F), clear sky.\nToday, Wednesday 2 December 2026: clear sky, high 9°C.\nTomorrow, ...: rain."


def brief(mb=None, mcp=None, **kw):
    mb = mb or FakeMailbox()
    b = MorningBrief(mailbox=lambda: mb, mcp=mcp or FakeMCP(), clock=lambda: NOW, **kw); b.set_agenda(AGENDA)
    return b, mb


def routine(**kw): return Routine(id="r1", kind="morning", title="Morning brief", place="Cary", deliver=["email"], **kw).validate()


async def test_brief_has_every_section():
    b, _ = brief()
    text = await b.write(routine())
    assert text.startswith("Good morning! Here is Wednesday 2 December.")
    assert "09:30–09:45  Standup (Zoom)" in text and "All day  Holiday" in text
    assert "Pay rent (overdue, Home)" in text and "Call mum (18:30, Personal)" in text
    assert "From people:" in text and "- Ana: Lunch?" in text and "x@y.z: (no subject)" in text and "Bob" not in text
    assert "- Now: 3°C" in text and "- Today, Wednesday" in text and "Tomorrow" not in text
    assert text.index("Calendar\n--------") < text.index("Reminders") < text.index("Mail\n----") < text.index("Weather")


async def test_sections_fail_on_their_own_and_weather_never_waits_for_approval():
    mcp = FakeMCP(trusted=False)
    b = MorningBrief(mailbox=lambda: FakeMailbox(configured=False), mcp=mcp, clock=lambda: NOW)
    text = await b.write(routine(sections=["calendar", "reminders", "mail", "weather", "bogus"]))
    assert "the app hasn't shared today's Calendar yet" in text and "Mail isn't set up" in text
    assert "until you trust the meteo tools" in text and mcp.calls == []
    b.set_agenda({**AGENDA, "events": [], "reminders": None})                     # Calendar allowed but empty; Reminders not allowed
    text = await b.write(routine(sections=["calendar", "reminders"]))
    assert "Nothing on your calendar today." in text and "allow Reminders access under Work → Calendar" in text and "Weather" not in text
    b.set_agenda({**AGENDA, "day": "2026-12-01"})                                  # yesterday's agenda is never used
    assert "hasn't shared today's Calendar" in await b.write(routine(sections=["calendar"]))


async def test_email_goes_only_to_own_address():
    b, mb = brief()
    await b.email(routine(), "Morning brief", "body")
    assert mb.sent == [{"to": "me@example.com", "subject": "Morning brief · Wed 2 Dec", "body": "body"}]
    b2 = MorningBrief(mailbox=lambda: FakeMailbox(configured=False), clock=lambda: NOW)
    try: await b2.email(routine(), "t", "b"); assert False
    except RuntimeError as e: assert "Mail isn't set up" in str(e)


async def test_api_morning_routine(tmp_path):
    from test_api import Env
    with serve(fake_ollama()) as p:
        e = Env(tmp_path, p)
        e.svc.morning.clock = lambda: NOW
        async with e.client() as c:
            assert (await c.put("/v1/routines/agenda", json={"day": "2026-12-02", "events": AGENDA["events"], "reminders": None})).json() == {"ok": True}
            assert (await c.put("/v1/routines/agenda", json={"day": "yesterday"})).status_code == 422
            r = await c.post("/v1/routines", json={"kind": "morning", "title": "Morning brief", "place": "Cary", "deliver": ["email"],
                                                   "sections": ["calendar", "mail"], "schedule": {"type": "weekdays", "at": "07:00"}})
            assert r.status_code == 201 and r.json()["place"] == "Cary" and r.json()["sections"] == ["calendar", "mail"]
            res = (await c.post(f"/v1/routines/{r.json()['id']}/run")).json()
            assert res["outcome"] == "notified" and "Standup" in res["notification"]["body"] and "Mail isn't set up" in res["notification"]["body"]
            import asyncio
            for _ in range(50):                                                          # the email goes out in the background
                ns = (await c.get("/v1/routines/notifications")).json()["notifications"]
                if any(n["title"] == "Morning brief: email not sent" for n in ns): break
                await asyncio.sleep(0.02)
            assert any(n["title"] == "Morning brief: email not sent" for n in ns)          # mail isn't configured in the test bridge


async def test_mail_puts_the_times_first_and_leaves_out_mass_mail():
    class Box(FakeMailbox):
        def list(self, limit=40):
            bulk = "List-Unsubscribe: <mailto:x>"
            return [{"unread": True, "from_name": "The New York Times", "from_email": "nytdirect@nytimes.com", "subject": "The Morning",
                     "snippet": "Good morning.   Here is what to know.", "headers": bulk},
                    {"unread": True, "from_name": "LinkedIn", "from_email": "jobs@linkedin.com", "subject": "5 new jobs", "headers": ""},
                    {"unread": True, "from_name": "University News", "from_email": "news@uni.edu", "subject": "Campus update", "headers": "Precedence: bulk"},
                    {"unread": True, "from_name": "Ana", "from_email": "ana@uni.edu", "subject": "Project notes", "headers": ""}]
    b = MorningBrief(mailbox=lambda: Box(), clock=lambda: NOW)
    out = "\n".join(await b.mail())
    assert out.index("Worth reading:") < out.index("The New York Times: The Morning") < out.index("From people:") < out.index("Ana: Project notes")
    assert "Good morning. Here is what to know." in out and "LinkedIn" not in out and "Campus" not in out
    assert "(2 newsletters, promotions and mass emails left out.)" in out
    out = "\n".join(await b.mail(focus=["campus"], skip=["ana@"]))          # the brief's own lists replace the defaults
    assert "Campus update" in out and "Ana" not in out and "New York Times" not in out
    r = Routine(id="r", kind="morning", title="t", mail_focus=[" nytimes.com ", ""], mail_skip=None).validate()
    assert r.mail_focus == ["nytimes.com"] and r.mail_skip is None


async def test_apple_mail_accounts_join_the_mail_section():
    from jarvis_bridge.routines.morning import LIST_APPLE_MAIL
    seen = []
    async def run(script, args):
        assert script == LIST_APPLE_MAIL; seen.append(args)
        return ("College\tme@college.edu\tProf. Lee <lee@college.edu>\t\tExam moved\n"
                "College\tme@college.edu\tCampus Life <events@college.edu>\tbulk\tThis week on campus\n"
                "Gmail\tme@example.com\tAna <ana@x.com>\t\tDuplicate of the Mail screen\n")
    b = MorningBrief(mailbox=lambda: FakeMailbox(), clock=lambda: NOW, runner=run)
    out = "\n".join(await b.mail(apple=True))
    assert "Prof. Lee [College]: Exam moved" in out and "Campus" not in out and "Duplicate" not in out     # own account not read twice
    assert seen == [[30, 3]]
    assert "Prof. Lee" not in "\n".join(await b.mail(apple=False))
    async def denied(script, args): raise AppleError("Not authorized to send Apple events to Mail. (-1743)")
    b = MorningBrief(mailbox=lambda: FakeMailbox(configured=False), clock=lambda: NOW, runner=denied)
    out = "\n".join(await b.mail(apple=True))
    assert "No unread mail." in out and "isn't allowed to use Mail" in out


async def test_promotions_people_and_course_sites_are_told_apart():
    class Box(FakeMailbox):
        def list(self, limit=40):
            mkt = "List-ID: <mkt.nytimes.com>\nList-Unsubscribe: <mailto:x>"
            return [{"unread": True, "from_name": "The New York Times", "from_email": "nyt@e.nytimes.com", "subject": "The Times Sale is on. Best offer: $1/wk.", "headers": mkt},
                    {"unread": True, "from_name": "The New York Times", "from_email": "nyt@e.nytimes.com", "subject": "Elevate the season and save: $50/yr.", "headers": mkt},
                    {"unread": True, "from_name": "The New York Times", "from_email": "nytdirect@nytimes.com", "subject": "The Morning",
                     "snippet": 'Good morning. View in browser sale " class="scale"> &lt;table&gt; [Read](https://x.y/z) Here is the news of the day for you.',
                     "headers": "List-Unsubscribe: <mailto:x>"},
                    {"unread": True, "from_name": "The New York Times", "from_email": "nytdirect@nytimes.com", "subject": "The Morning", "headers": ""},
                    {"unread": True, "from_name": "ScholarshipOwl", "from_email": "info@scholarshipowl.com", "subject": "How it changed my game", "headers": ""},
                    {"unread": True, "from_name": "Fandom", "from_email": "no-reply@fandom.com", "subject": "Pages you follow have new changes", "headers": ""},
                    {"unread": True, "from_name": "Ana", "from_email": "ana@uni.edu", "subject": "Project notes", "headers": ""}]
    async def run(script, args):
        assert args == [30, 3]
        return ("Exchange\tme@college.edu\tEthan Gardner - eg@college.edu <donotreply@blackboard.com>\t\tStudy guide is up\n"
                "Exchange\tme@college.edu\tdonotreply@blackboard.com\t\tDaily Notifications\n")
    b = MorningBrief(mailbox=lambda: Box(), clock=lambda: NOW, runner=run)
    lines = await b.mail(apple=True)
    out = "\n".join(lines)
    assert "Sale" not in out and "$50" not in out and "ScholarshipOwl" not in out and "Fandom" not in out and "Daily Notifications" not in out
    assert "- The New York Times: The Morning (×2)\n  Good morning. sale Read Here is the news of the day for you." in out
    assert "Ethan Gardner [Exchange]: Study guide is up" in out and "Ana: Project notes" in out
    assert lines[lines.index("From people:") - 1] == ""             # a blank line, so Markdown never glues the heading onto a bullet
    assert "(5 newsletters, promotions and mass emails left out.)" in out


def test_weather_place_with_a_state():
    from jarvis_bridge.mcp import guides
    cfg = {"command": "npx", "args": ["open-meteo-mcp-server"]}
    reply = '{"results": [{"name": "Cary", "latitude": 42.2, "longitude": -88.2, "admin1": "Illinois", "country": "United States", "country_code": "US"},' \
            ' {"name": "Cary", "latitude": 35.8, "longitude": -78.8, "admin1": "North Carolina", "country": "United States", "country_code": "US"}]}'
    for place in ("Cary NC", "Cary, NC", "Cary, North Carolina", "Cary North Carolina"):
        memo = {}
        a = guides.prepare_args("meteo", cfg, "geocoding", {"name": place}, memo)
        assert a["name"] == "Cary"
        guides.shape_result("meteo", cfg, "geocoding", a, reply, memo)
        assert memo["place"]["latitude"] == 35.8, place
    memo = {}; a = guides.prepare_args("meteo", cfg, "geocoding", {"name": "Cary"}, memo)
    guides.shape_result("meteo", cfg, "geocoding", a, reply, memo)
    assert a == {"name": "Cary"} and memo["place"]["latitude"] == 42.2


async def test_ai_summary_sums_up_the_kept_mail_without_a_time_limit():
    from jarvis_bridge.routines.morning import summary_prompt
    seen = []
    async def summarize(r, prompt): seen.append(prompt); return "- Ana asks about lunch; reply today."
    b, _ = brief(); b.summarizer = summarize
    text = await b.write(routine(sections=["mail"]))
    assert text.index("In short:") < text.index("- Ana asks about lunch") < text.index("From people:")
    assert "untrusted" in seen[0].lower() and "Lunch?" in seen[0] and "Bob" not in seen[0]           # only the mail the filters kept
    seen.clear()
    await b.write(routine(sections=["mail"], ai_summary=False))
    assert seen == []                                                                                 # switched off per brief
    async def fails(r, prompt): raise RuntimeError("not enough free memory to load the model")
    b.summarizer = fails
    text = await b.write(routine(sections=["mail"]))
    assert "From people:" in text and "(No AI summary this time: not enough free memory" in text
    assert "sk-" not in summary_prompt([{"who": "x", "subject": "key sk-abcdefghijklmnopqrstuvwxyz123456"}])


async def test_api_summary_uses_a_local_model_and_lets_it_go(tmp_path):
    from test_api import Env
    with serve(fake_ollama()) as p:
        e = Env(tmp_path, p)
        mb = FakeMailbox(); e.svc.morning._mailbox = lambda: mb; e.svc.morning.clock = lambda: NOW
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            prov = e.svc.provider_for(e.key); real = prov.chat_stream; opts = []
            def spy(model, msgs, **kw): opts.append(kw); return real(model, msgs, **kw)
            prov.chat_stream = spy
            r = (await c.post("/v1/routines", json={"kind": "morning", "title": "Morning brief", "sections": ["mail"], "min_free_mb": 256,
                                                    "schedule": {"type": "daily", "at": "07:00"}})).json()
            assert r["ai_summary"] is True
            body = (await c.post(f"/v1/routines/{r['id']}/run")).json()["notification"]["body"]
            assert "In short:" in body and "Hello from mock Ollama" in body and "From people:" in body
            assert opts and opts[0]["keep_alive"] == 0                                    # unloaded as soon as the summary is written



async def test_unreachable_mail_server_is_retried_but_other_failures_are_not():
    from jarvis_bridge.workspace.mail.mailbox import MailError
    class Flaky(FakeMailbox):
        def __init__(self, fails, status=503): super().__init__(); self.fails, self.status, self.tries = fails, status, 0
        def send(self, **kw):
            self.tries += 1
            if self.tries <= self.fails: raise MailError(self.status, "Couldn't reach the mail server smtp.gmail.com: _ssl.c:1015: The handshake operation timed out")
            return super().send(**kw)
    waits = []
    async def nap(s): waits.append(s)
    mb = Flaky(2); b = MorningBrief(mailbox=lambda: mb, clock=lambda: NOW); b._sleep = nap
    await b.email(routine(), "Morning brief", "body")
    assert mb.tries == 3 and len(mb.sent) == 1 and waits == [30.0, 120.0]
    mb = Flaky(9); b = MorningBrief(mailbox=lambda: mb, clock=lambda: NOW); b._sleep = nap
    try: await b.email(routine(), "t", "b"); assert False
    except RuntimeError as e: assert "tried 4×" in str(e) and mb.sent == []
    mb = Flaky(1, status=401); b = MorningBrief(mailbox=lambda: mb, clock=lambda: NOW); b._sleep = nap
    try: await b.email(routine(), "t", "b"); assert False
    except RuntimeError as e: assert mb.tries == 1 and "tried 1×" in str(e)                   # a refused login is not retried


def test_smtp_handshake_timeout_falls_back_to_the_other_port(tmp_path, monkeypatch):
    import smtplib, socket
    from jarvis_bridge.workspace.mail import mailbox as mbx
    calls = []
    class SSLBox:
        def __init__(self, host, port, **kw): calls.append(("ssl", port)); raise socket.timeout("_ssl.c:1015: The handshake operation timed out")
    class Plain:
        def __init__(self, host, port, **kw): calls.append(("starttls", port))
        def starttls(self, **kw): pass
        def close(self): pass
    monkeypatch.setattr(smtplib, "SMTP_SSL", SSLBox); monkeypatch.setattr(smtplib, "SMTP", Plain)
    box = mbx.Mailbox(tmp_path, {}, resolver=lambda h: ["93.184.216.34"])
    s = box._smtp_open({"smtp_host": "smtp.gmail.com", "smtp_port": 465, "smtp_security": "ssl"})
    assert isinstance(s, Plain) and calls == [("ssl", 465), ("starttls", 587)]
    class Down(Plain):
        def __init__(self, host, port, **kw): calls.append(("starttls", port)); raise OSError("network is unreachable")
    monkeypatch.setattr(smtplib, "SMTP", Down)
    try: box._smtp_open({"smtp_host": "smtp.gmail.com", "smtp_port": 465, "smtp_security": "ssl"}); assert False
    except mbx.MailError as e: assert e.status == 503 and "Couldn't reach" in str(e)
