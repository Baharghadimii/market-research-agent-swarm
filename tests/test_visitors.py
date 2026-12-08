"""What strangers can and cannot do on the public site."""
import sqlite3
import threading
import time

import pytest
import requests

from test_routes import (  # noqa: F401  (fixtures)
    OWNER_KEY, PROMPT, clear_jobs, client, clock, run_report, server, store, stub_pipeline, temp_db, wait_job,
)
from tools import evidence

# site_healthcheck reads the real .env when imported. Tests must never see real keys.
with pytest.MonkeyPatch.context() as _patch:
    _patch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    from tools import site_healthcheck


@pytest.fixture(autouse=True)
def fresh_limits():
    server.VISITOR_RUNS.clear()


def make_visitor(ip="203.0.113.5"):
    c = server.app.test_client()
    c.environ_base["HTTP_X_FORWARDED_FOR"] = ip
    return c


@pytest.fixture
def visitor(client):
    return make_visitor()


def test_owner_actions_are_refused(client, visitor):
    mine = run_report(client)
    tracker = client.post(f"/reports/{mine}/track").get_json()["tracker"]["id"]
    for method, url in [
        ("DELETE", f"/reports/{mine}"), ("POST", f"/reports/{mine}/track"), ("DELETE", f"/trackers/{tracker}"),
        ("POST", f"/reports/{mine}/notion"), ("POST", f"/reports/{mine}/feature"),
        ("POST", "/research"), ("POST", "/preview-pasted"),
    ]:
        resp = visitor.open(url, method=method, json={"prompt": PROMPT, "featured": True})
        assert resp.status_code == 403, (method, url)
    kept = client.get(f"/reports/{mine}").get_json()
    assert kept["tracker"]["id"] == tracker and not kept["saved"]["featured"]


@pytest.mark.parametrize("sent", ["", "wrong", OWNER_KEY + "x"])
def test_wrong_owner_key_is_a_visitor(client, sent):
    c = server.app.test_client()
    assert c.get("/me", headers={"X-Swarm-Owner": sent}).get_json() == {"owner": False}
    assert client.get("/me").get_json() == {"owner": True}


@pytest.mark.parametrize("key", [None, ""])
def test_no_key_on_the_server_means_nobody_is_owner(client, monkeypatch, key):
    monkeypatch.delenv("OWNER_KEY") if key is None else monkeypatch.setenv("OWNER_KEY", key)
    assert client.get("/me").get_json() == {"owner": False}
    assert client.get("/me", headers={"X-Swarm-Owner": ""}).get_json() == {"owner": False}


def test_private_reports_are_hidden_until_featured(client, visitor):
    mine = run_report(client)
    assert visitor.get("/reports").get_json()["reports"] == []
    assert visitor.get(f"/reports/{mine}").status_code == 404
    assert visitor.post(f"/reports/{mine}/deeper", json={"index": 0}).status_code == 404

    client.post(f"/reports/{mine}/feature", json={"featured": True})
    assert [r["id"] for r in visitor.get("/reports").get_json()["reports"]] == [mine]
    assert visitor.get(f"/reports/{mine}").status_code == 200

    client.post(f"/reports/{mine}/feature", json={"featured": False})
    assert visitor.get(f"/reports/{mine}").status_code == 404


def test_visitor_report_opens_by_link_and_stays_out_of_the_owners_list(client, visitor):
    theirs = run_report(visitor)
    assert make_visitor("198.51.100.9").get(f"/reports/{theirs}").status_code == 200
    assert visitor.get("/reports").get_json()["reports"] == []
    index = client.get("/reports").get_json()
    assert index["reports"] == []
    assert [r["id"] for r in index["visitor_reports"]] == [theirs]
    assert client.delete(f"/reports/{theirs}").status_code == 200


def test_same_question_does_not_reveal_the_owners_report(client, visitor, clock):
    mine = run_report(client)
    clock.advance(days=1)
    theirs = run_report(visitor)
    report = visitor.get(f"/reports/{theirs}").get_json()
    assert report["compare"] is None and mine not in str(report)


def test_featured_report_shows_no_notion_link_tracker_or_private_parent(client, visitor):
    mine = run_report(client)
    job = client.post(f"/reports/{mine}/deeper", json={"index": 0}).get_json()["job_id"]
    deep = wait_job(client, job)["report_id"]
    store.set_setting(f"notion:{deep}", "https://notion.test/private")
    client.post(f"/reports/{deep}/track")
    client.post(f"/reports/{deep}/feature", json={"featured": True})
    report = visitor.get(f"/reports/{deep}").get_json()
    assert report["notion_url"] is None and report["tracker"] is None
    assert report["saved"]["parent_id"] is None


def test_visitor_reports_never_reach_notion(client, visitor, monkeypatch):
    sent = []
    monkeypatch.setattr(server, "auto_send_to_notion", sent.append)
    run_report(visitor)
    assert sent == []
    mine = run_report(client)
    assert sent == [mine]


def test_visitor_cannot_change_the_saved_site_address_or_paste(visitor, monkeypatch):
    seen = {}

    def pipeline(prompt, pasted=None, *args):
        seen["pasted"] = pasted
        return {"opportunities": []}

    monkeypatch.setattr(server, "run_pipeline", pipeline)
    r = visitor.post("/jobs", json={"prompt": PROMPT, "pasted": {"reddit": "x" * 500}},
                     headers={"X-Forwarded-Proto": "https", "Host": "evil.example"})
    wait_job(visitor, r.get_json()["job_id"])
    assert seen["pasted"] is None
    assert store.get_setting("public_base") is None


def test_three_runs_a_day_each_deep_dives_included(visitor):
    first = run_report(visitor)
    run_report(visitor)
    job = visitor.post(f"/reports/{first}/deeper", json={"index": 0}).get_json()["job_id"]
    wait_job(visitor, job)
    assert visitor.post("/jobs", json={"prompt": PROMPT}).status_code == 429
    assert visitor.post(f"/reports/{first}/deeper", json={"index": 0}).status_code == 429
    assert make_visitor("198.51.100.9").post("/jobs", json={"prompt": PROMPT}).status_code == 202


def test_a_visitor_cannot_fake_a_new_address(client):
    # Caddy writes the real address last, so a made-up one before it changes nothing.
    for i in range(3):
        run_report(make_visitor(f"10.0.0.{i}, 203.0.113.5"))
    assert make_visitor("10.9.9.9, 203.0.113.5").post("/jobs", json={"prompt": PROMPT}).status_code == 429


def test_one_home_network_counts_as_one_visitor():
    with server.app.test_request_context(headers={"X-Forwarded-For": "2001:db8:1:2::1"}):
        a = server.visitor_key()
    with server.app.test_request_context(headers={"X-Forwarded-For": "2001:db8:1:2:ffff::9"}):
        assert server.visitor_key() == a


def test_the_owner_has_no_visitor_limit(client):
    for _ in range(5):
        run_report(client)


def test_many_requests_at_once_start_only_two(client, monkeypatch):
    release = threading.Event()

    def slow(*args, **kwargs):
        release.wait(10)
        return {"opportunities": []}

    monkeypatch.setattr(server, "run_pipeline", slow)
    codes = []

    def ask(i):
        codes.append(make_visitor(f"198.51.100.{i}").post("/jobs", json={"prompt": PROMPT}).status_code)

    threads = [threading.Thread(target=ask, args=(i,)) for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    try:
        assert sorted(codes) == [202] * 2 + [429] * 18
    finally:
        release.set()
        deadline = time.time() + 5
        while server._running_jobs() and time.time() < deadline:
            time.sleep(0.02)


def test_daily_limit_stops_visitors(visitor, monkeypatch):
    store.record_spend(2.90, "earlier runs")
    resp = visitor.post("/jobs", json={"prompt": PROMPT})
    assert resp.status_code == 429 and "budget" in resp.get_json()["error"]


def test_failed_run_hides_the_details(client, visitor, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(server, "run_pipeline", broken)
    job_id = visitor.post("/jobs", json={"prompt": PROMPT}).get_json()["job_id"]
    assert wait_job(visitor, job_id)["error"] == "The run failed. Please try again."
    assert client.get(f"/jobs/{job_id}").get_json()["error"] == "secret detail"
    mine = client.post("/jobs", json={"prompt": PROMPT}).get_json()["job_id"]
    assert visitor.get(f"/jobs/{mine}").status_code == 404


def test_youtube_key_never_reaches_a_report(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "AIza-very-secret")

    class Refused:
        def __init__(self, url, params):
            self.url = requests.Request("GET", url, params=params).prepare().url

        def raise_for_status(self):
            raise requests.HTTPError(f"403 Client Error: Forbidden for url: {self.url}")

    monkeypatch.setattr(evidence.requests, "get", lambda url, params=None, **kw: Refused(url, params))
    _, entry = evidence._run_one_connector({"type": "youtube_comments", "query": "a"})
    assert entry["status"] == "failed" and "403" in entry["detail"]
    assert "AIza" not in str(entry)
    assert "AIza" not in evidence.safe_error(ValueError("bad https://x.test/a?key=AIza-very-secret&b=1 end"))


def test_old_database_gains_the_new_columns():
    with sqlite3.connect(store.DB_PATH) as conn:
        conn.executescript(store.SCHEMA)
        conn.execute("INSERT INTO reports (id, created_at, prompt, prompt_key, kind, report_json) "
                     "VALUES ('old', '2026-01-01', 'p', 'p', 'report', '{}')")
    saved = store.get_report("old")["saved"]
    assert saved["visitor"] == 0 and saved["featured"] == 0
    assert [r["id"] for r in store.list_reports()] == ["old"]


def test_health_check_sends_the_key_and_ignores_the_daily_limit(monkeypatch):
    monkeypatch.setenv("OWNER_KEY", "k")
    sent = {}

    def post(url, **kw):
        sent.update(kw)
        return type("R", (), {"status_code": 429, "text": "limit"})()

    monkeypatch.setattr(site_healthcheck.requests, "post", post)
    healthy, _ = site_healthcheck.check()
    assert healthy and sent["headers"] == {"X-Swarm-Owner": "k"}
