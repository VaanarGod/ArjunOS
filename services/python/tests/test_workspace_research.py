# SPDX-License-Identifier: AGPL-3.0-only
"""Deep research (ported from Odysseus): the loop with a scripted model, fake search and pages; the fetch guard."""
import asyncio, ipaddress, json
import httpx, pytest
from jarvis_bridge.tools.websearch import SearchResult
from jarvis_bridge.workspace.research.engine import DeepResearcher
from jarvis_bridge.workspace.research.fetch import fetch_webpage_content, check_public_url
from jarvis_bridge.workspace.research.service import ResearchJobs, extract_sources
from jarvis_bridge.security.netguard import EndpointRejected


class FakeSearch:
    def __init__(self): self.queries = []
    async def search(self, q, max_results=5):
        self.queries.append(q)
        return [SearchResult("Rust 2.0 release notes", "https://example.org/rust-2", "Rust 2.0 ships"),
                SearchResult("Rust blog", "https://blog.example.org/rust", "Announcing")]

async def fake_fetch(url, **kw):
    return {"success": True, "title": "Page " + url, "content": "Rust 2.0 was released in 2026 with a new borrow checker. " * 20}

def scripted_llm():
    calls = []
    async def llm(messages, temperature=0.3, max_tokens=4096, timeout=60):
        sys_ = messages[0]["content"] if messages else ""
        body = "\n".join(m["content"] for m in messages)
        calls.append(body[:120])
        if "Extract relevant information" in sys_:
            return json.dumps({"rational": "on topic", "evidence": "Rust 2.0 was released in 2026.", "summary": "Rust 2.0 shipped in 2026 with a new borrow checker."})
        if '"actions"' in body: return json.dumps({"actions": [{"tool": "web_search", "query": "rust 2.0 release"}]})
        if "JSON array" in body or "search queries" in body.lower(): return '["rust 2.0 release date"]'
        if "STOP" in body or "CONTINUE" in body: return "STOP"
        if "category" in body.lower() and "product" in body.lower(): return "none"
        return "## Rust 2.0\n\nRust 2.0 shipped in 2026 [1]."
    llm.calls = calls
    return llm


def test_research_loop_produces_report_with_sources():
    s = FakeSearch(); llm = scripted_llm(); events = []
    r = DeepResearcher(llm_endpoint="", llm_model="qwen3:32b", max_rounds=2, min_rounds=1, max_time=60,
                       progress_callback=events.append, llm=llm, search=s, fetcher=fake_fetch)
    report = asyncio.run(r.research("When was Rust 2.0 released and what changed?"))
    assert "Rust 2.0" in report and s.queries
    assert {e.get("phase") for e in events} >= {"planning", "searching", "writing"}
    assert extract_sources(r.findings)[0]["url"].startswith("https://")


def test_browser_actions_become_text_fetches():
    r = DeepResearcher(llm_endpoint="", llm_model="m", llm=scripted_llm(), search=FakeSearch(), fetcher=fake_fetch)
    from jarvis_bridge.workspace.research.navigator import ResearchAction
    acts = r._normalize_research_actions([ResearchAction("browser_read", {"url": "https://x.org/a"}),
                                          ResearchAction("private_browser", {"action": "read", "url": "https://x.org/b"})], max_actions=4)
    acts = acts[0] if isinstance(acts, tuple) else acts
    assert all(a.tool == "web_fetch" for a in acts)


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1"])
def test_fetch_guard_refuses_non_public_hosts(ip):
    with pytest.raises(EndpointRejected):
        check_public_url("http://evil.example/x", offline=False, resolver=lambda h: [ipaddress.ip_address(ip)])


def test_fetch_rechecks_redirects_and_offline():
    pub = lambda h: [ipaddress.ip_address("127.0.0.1" if h == "internal.example" else "93.184.216.34")]
    t = httpx.MockTransport(lambda req: httpx.Response(302, headers={"location": "http://internal.example/admin"}))
    out = asyncio.run(fetch_webpage_content("https://site.example/", transport=t, resolver=pub))
    assert not out["success"] and "not a public" in out["error"]
    ok = httpx.MockTransport(lambda req: httpx.Response(200, headers={"content-type": "text/html"}, text="<title>T</title><p>Hello world</p><script>x()</script>"))
    page = asyncio.run(fetch_webpage_content("https://site.example/", transport=ok, resolver=pub))
    assert page["success"] and page["title"] == "T" and "Hello world" in page["content"] and "x()" not in page["content"]
    assert "offline" in asyncio.run(fetch_webpage_content("https://site.example/", offline=True, transport=ok, resolver=pub))["error"]


def test_jobs_run_save_continue_and_delete(tmp_path):
    async def go():
        jobs = ResearchJobs(tmp_path, search=FakeSearch(), fetcher=fake_fetch)
        a = jobs.start("When was Rust 2.0 released?", "local|qwen3:32b", scripted_llm(), max_rounds=1)
        while jobs.running(): await asyncio.sleep(0.01)
        d = jobs.load(a["id"])
        assert d["status"] == "done", d.get("error")
        assert "## Research Summary" in d["report"] and d["sources"]
        b = jobs.start("And what about async?", "local|qwen3:32b", scripted_llm(), max_rounds=1, continue_from=a["id"])
        while jobs.running(): await asyncio.sleep(0.01)
        assert jobs.load(b["id"])["parent"] == a["id"]
        assert [r["id"] for r in jobs.library()] == [b["id"], a["id"]]
        assert jobs.delete(a["id"]) and jobs.load(a["id"]) is None
        with pytest.raises(KeyError): jobs.load("../../etc")
    asyncio.run(go())
