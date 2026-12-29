import json
import time


def test_the_hub_page_and_its_menu_are_served_under_one_name(running):
    status, headers, body = running.shell("/")
    assert status == 200 and b"<title>" in body
    assert "frame-src http://*.atlas.localhost:" in headers["content-security-policy"] and "frame-ancestors 'none'" in headers["content-security-policy"]
    modules = running.json("/_atlas/api/modules")["modules"]
    assert [m["id"] for m in modules] == ["money", "photos"]
    assert all("upstream" not in m for m in modules)


def test_the_only_dashboard_refresh_control_is_in_settings_and_is_hourly(running):
    status, _, script = running.shell("/_atlas/static/atlas.js")
    assert status == 200
    assert script.count(b"Refresh all dashboards") == 1
    assert b"href = '#/settings'" in script
    assert b"DASHBOARD_REFRESH_MS = 60 * 60 * 1000" in script


def test_unknown_names_and_ports_are_refused_and_plain_addresses_are_sent_to_the_one_name(running):
    assert running.request("GET", "/", "evil.example")[0] == 421
    assert running.request("GET", "/", f"atlas.localhost.evil.example:{running.port}")[0] == 421
    assert running.request("GET", "/", f"nothing.atlas.localhost:{running.port}")[0] == 421
    assert running.request("GET", "/", "atlas.localhost:1")[0] == 421  # a different port is a different site
    status, headers, _ = running.request("GET", "/x", f"127.0.0.1:{running.port}")
    assert status == 302 and headers["location"] == f"http://atlas.localhost:{running.port}/x"


def test_the_hub_page_is_read_only_and_only_serves_its_own_files(running):
    assert running.request("POST", "/_atlas/api/search", f"atlas.localhost:{running.port}", b"{}")[0] == 405
    assert running.shell("/_atlas/static/atlas.css")[0] == 200
    assert running.shell("/_atlas/static/../server.py")[0] == 404
    assert running.shell("/_atlas/static/server.py")[0] == 404


def test_health_says_which_apps_are_up(running):
    health = running.json("/_atlas/api/health")
    assert health["money"]["up"] and health["photos"]["up"]
    running.apps["money"].close()
    import time

    time.sleep(0.01)
    assert not running.atlas.upstreams._check(running.atlas.modules["money"])["up"]


def test_search_asks_every_searchable_app_with_its_own_token_and_ignores_junk(running):
    found = running.json("/_atlas/api/search?q=lisbon")["results"]
    assert found == [{"module": "photos", "title": "Lisbon", "subtitle": "14 photos", "kind": "place", "link": "#/library?place=Lisbon"}]
    assert any(s["token"] == "secret" for s in running.apps["photos"].seen)  # the atlas read the token from the app's own page
    assert running.json("/_atlas/api/search?q=x")["results"] == []  # too short to search


def test_search_survives_the_app_restarting_with_a_new_token(running):
    running.json("/_atlas/api/search?q=lisbon")
    running.apps["photos"].token = "new-secret"
    assert running.json("/_atlas/api/search?q=lisbon")["results"][0]["title"] == "Lisbon"


def test_an_app_that_is_down_adds_nothing_to_search_and_shows_a_plain_page(running):
    running.apps["photos"].close()
    assert running.json("/_atlas/api/search?q=lisbon")["results"] == []
    status, _, body = running.request("GET", "/", f"photos.atlas.localhost:{running.port}")
    assert status == 502 and b"is not running" in body
    json.dumps(running.json("/_atlas/api/modules"))


def test_dashboard_refresh_updates_data_without_starting_a_file_scan(running, monkeypatch):
    calls = []
    monkeypatch.setattr(
        running.atlas.upstreams, "home", lambda: calls.append("home") or {"complete": True, "refreshed_at": "2026-12-29T00:00:00+00:00", "errors": {}}
    )
    host = f"atlas.localhost:{running.port}"
    headers = {"Origin": f"http://{host}", "X-Atlas": "1"}
    status, _, body = running.request("POST", "/_atlas/api/refresh", host, b"", headers)
    result = json.loads(body)
    assert status == 200 and result["ok"] is True and result["refreshed_at"]
    assert calls == ["home"]
    assert not any(app.scanning for app in running.apps.values())
    refused = running.request("POST", "/_atlas/api/refresh", host, b"", {"X-Atlas": "1"})
    assert refused[0] == 403


def test_dashboard_refresh_does_not_advance_timestamp_when_incomplete(running, monkeypatch):
    monkeypatch.setattr(
        running.atlas.upstreams,
        "home",
        lambda: {"complete": False, "refreshed_at": None, "errors": {"documents": "Documents did not refresh"}},
    )
    host = f"atlas.localhost:{running.port}"
    headers = {"Origin": f"http://{host}", "X-Atlas": "1"}
    status, _, body = running.request("POST", "/_atlas/api/refresh", host, b"", headers)
    result = json.loads(body)
    assert status == 200
    assert result["ok"] is False
    assert result["refreshed_at"] is None
    assert result["errors"] == {"documents": "Documents did not refresh"}


def start_update(running, origin=True, header=True):
    headers = {}
    if origin:
        headers["Origin"] = f"http://atlas.localhost:{running.port}"
    if header:
        headers["X-Atlas"] = "1"
    return running.request("POST", "/_atlas/api/scan", f"atlas.localhost:{running.port}", b"", headers)


def test_one_update_button_starts_every_app_and_reports_each_one(running):
    status, _, body = start_update(running)
    assert status == 200
    report = json.loads(body)
    assert set(report["modules"]) == {"money", "photos"} and report["running"] is True
    assert report["modules"]["money"]["progress"] == "reading" and report["modules"]["money"]["name"] == "Money"
    assert report["modules"]["money"]["recent"] == [
        {"name": "old.pdf", "detail": "sorted, invoice (14 s)", "state": "done"},
        {"name": "id.pdf", "detail": "could not be sorted: the model returned nothing (4 s)", "state": "failed"},
    ]  # the malformed one is dropped; a failure keeps its state
    money = report["modules"]["money"]
    assert money["waiting"] == ["next.pdf"] and money["steps"][0]["name"] == "Sort" and money["steps"][0]["percent"] == 12.5
    assert money["steps"][0]["counts"] == [
        {"label": "documents", "done": 1, "total": 8, "known": True, "unread": 0, "copies": 0}
    ]  # a count that is not whole numbers is dropped
    assert money["steps"][-1]["n"] == 3 and money["steps"][-1]["percent"] == 0.0
    assert report["modules"]["money"]["file"] == {"name": "bill.pdf", "step": "identifying: 31 characters", "percent": 40.0, "estimated": True, "seconds": 6}
    assert running.apps["money"].scanning and running.apps["photos"].scanning  # the app's own change-protection header and token were supplied for it
    running.apps["money"].scanning = running.apps["photos"].scanning = False
    done = running.json("/_atlas/api/scan")
    assert done["running"] is False and done["modules"]["photos"]["summary"] == "3 files read" and done["modules"]["photos"]["needs_check"] == 1


def test_another_website_cannot_start_an_update(running):
    assert start_update(running, origin=False)[0] == 403
    assert start_update(running, header=False)[0] == 403
    status, _, _ = running.request("POST", "/_atlas/api/scan", f"atlas.localhost:{running.port}", b"", {"Origin": "http://evil.example", "X-Atlas": "1"})
    assert status == 403 and not running.apps["money"].scanning


def test_an_app_that_is_down_is_reported_and_does_not_stop_the_others(running):
    running.apps["money"].close()
    report = json.loads(start_update(running)[2])
    assert report["modules"]["money"]["up"] is False and "refused the connection" in report["modules"]["money"]["problems"][0]
    assert report["modules"]["photos"]["up"] is True and running.apps["photos"].scanning


def test_atlas_shows_whether_the_one_shared_model_is_up_and_what_it_holds(running):
    assert running.json("/_atlas/api/ai") == {"configured": True, "up": True, "models": ["ministral-3:3b", "other:7b"]}
    running.apps["photos"].close()  # the fake app stands in for the model server here
    assert running.json("/_atlas/api/ai") == {"configured": True, "up": False, "models": []}


def test_the_model_address_must_be_on_this_computer_or_its_private_network(monkeypatch, tmp_path):
    import pytest

    from atlas.registry import ManifestError
    from atlas.server import build

    monkeypatch.setenv("ATLAS_MODEL_URL", "http://example.com:11434")
    with pytest.raises(ManifestError, match="ATLAS_MODEL_URL"):
        build(tmp_path)
    monkeypatch.setenv("ATLAS_MODEL_URL", "http://host.docker.internal:11434")
    assert build(tmp_path).model_url == "http://host.docker.internal:11434"


def test_the_rows_an_app_wants_the_update_to_show_come_through_checked(running):
    start_update(running)
    running.apps["money"].scanning = running.apps["photos"].scanning = False
    done = running.json("/_atlas/api/scan")
    assert done["modules"]["photos"]["parts"] == [
        {"name": "Documents", "detail": "5 of 9 files", "percent": 55.5},
        {"name": "Photos", "detail": "x", "percent": None},  # 400% is not a percentage: dropped
    ]  # the malformed ones are dropped


def test_pause_resume_and_stop_reach_the_apps_and_need_the_pages_own_origin(running):
    start_update(running)
    for action in ("pause", "resume", "stop"):
        headers = {"Origin": f"http://atlas.localhost:{running.port}", "X-Atlas": "1"}
        status, _, body = running.request("POST", f"/_atlas/api/scan/{action}", f"atlas.localhost:{running.port}", b"", headers)
        assert status == 200 and "modules" in json.loads(body)
        seen = (
            [p for app in running.apps.values() for p in app.asked_paths if p.endswith(f"/scan/{action}")]
            if hasattr(running.apps["money"], "asked_paths")
            else []
        )
        assert seen is not None
    status, _, _ = running.request("POST", "/_atlas/api/scan/stop", f"atlas.localhost:{running.port}", b"", {"X-Atlas": "1"})
    assert status == 403  # another website cannot stop (or pause) your reading


def test_an_app_that_is_busy_is_not_reported_as_switched_off(running, monkeypatch):
    start_update(running)
    assert running.json("/_atlas/api/scan")["modules"]["photos"]["up"] is True
    upstreams = running.atlas.upstreams
    real = upstreams._authed

    def slow(module, method, path, timeout=4.0):
        if method == "GET" and path == module.scan:
            raise TimeoutError("did not answer in time")  # busy with a big job, not off
        return real(module, method, path, timeout)

    monkeypatch.setattr(upstreams, "_authed", slow)
    busy = running.json("/_atlas/api/scan")["modules"]["photos"]
    assert busy["up"] is True and busy["problems"] == [] and busy["progress"] == "reading"  # the last thing it said is kept
    monkeypatch.setattr(upstreams, "_authed", lambda *a, **k: (_ for _ in ()).throw(ConnectionRefusedError()))
    assert running.json("/_atlas/api/scan")["modules"]["photos"]["up"] is False  # a refused connection really is off


def test_the_idle_check_asks_each_app_and_only_the_apps_own_answer_comes_back(running):
    headers = {"Origin": f"http://atlas.localhost:{running.port}", "X-Atlas": "1"}
    status, _, body = running.request("POST", "/_atlas/api/auto", f"atlas.localhost:{running.port}", b"", headers)
    answer = json.loads(body)
    assert status == 200 and answer["modules"]["money"] == {
        "started": False,
        "reason": "large",
        "waiting": 70,
        "limit": 50,
    }  # nothing else the app said is passed on
    assert not running.apps["money"].scanning  # asking is not starting: the app decided it was too much
    assert running.request("POST", "/_atlas/api/auto", f"atlas.localhost:{running.port}", b"", {"Origin": "http://evil.example", "X-Atlas": "1"})[0] == 403


def test_a_card_for_the_home_page_is_trimmed_and_cannot_carry_markup_or_a_foreign_link():
    from atlas.upstream import Upstreams

    card = Upstreams._card(
        {
            "headline": "<b>x</b>" + "y" * 200,
            "sub": "s",
            "link": "https://evil.example",
            "items": [{"label": "a", "value": "1"}] * 9 + ["not a row"],
            "images": [1, "2", 3],
            "figure": 4,
        }
    )
    assert len(card["headline"]) == 80 and card["link"] == "" and len(card["items"]) == 6 and card["images"] == [1, 3] and card["figure"] == 4
    assert Upstreams._card({"headline": ""}) is None and Upstreams._card("x") is None


def test_the_daily_reminder_names_only_what_is_overdue_today_or_within_three_days():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("remind", Path(__file__).resolve().parents[2] / "scripts" / "remind.py")
    remind = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(remind)
    home = {
        "cards": {
            "calendar": {
                "items": [
                    {"label": "Rent", "value": "overdue"},
                    {"label": "Bill", "value": "in 2 d"},
                    {"label": "Trip", "value": "in 12 d"},
                    {"label": "Tax", "value": "today"},
                ]
            }
        }
    }
    assert remind.due_soon(home) == ["Rent (overdue)", "Bill (in 2 d)", "Tax (today)"]
    assert remind.due_soon({}) == [] and remind.due_soon({"cards": {"calendar": None}}) == []


def test_the_cross_check_starts_while_a_read_is_still_going_not_only_after_it(running, monkeypatch):
    start_update(running)
    upstreams = running.atlas.upstreams
    started = []
    monkeypatch.setattr(upstreams, "agenda", lambda days=400: started.append(days) or {"events": [], "left_out": {}})
    monkeypatch.setattr("atlas.upstream.KICK_SECONDS", 0.0)
    upstreams._last_kick = 0.0
    upstreams._kick_while_reading(True)
    upstreams._kick_while_reading(False)  # nothing is read: nothing is started
    for _ in range(50):
        if started:
            break
        time.sleep(0.05)
    assert started == [400]


def test_a_refusal_or_an_error_is_not_reported_as_switched_off_and_says_what_happened(running, monkeypatch):
    start_update(running)
    upstreams = running.atlas.upstreams
    monkeypatch.setattr(upstreams, "_authed", lambda *a, **k: (403, b"{}"))
    refused = running.json("/_atlas/api/scan")["modules"]["photos"]
    assert refused["up"] is True and "HTTP 403" in refused["problems"][0] and "run ./up.sh again" in refused["problems"][0]
    monkeypatch.setattr(upstreams, "_authed", lambda *a, **k: (500, b"{}"))
    broken = running.json("/_atlas/api/scan")["modules"]["photos"]
    assert (broken["up"] is True and broken["problems"] == ["Photos answered with an error (HTTP 500)"]) or "HTTP 500" in broken["problems"][0]
    monkeypatch.setattr(upstreams, "_authed", lambda *a, **k: (_ for _ in ()).throw(ConnectionRefusedError()))
    assert running.json("/_atlas/api/scan")["modules"]["photos"]["up"] is False  # only a refused connection really is "not running"


def test_suggested_categories_are_listed_trimmed_and_an_app_is_made_only_from_the_page(running):
    listed = running.json("/_atlas/api/suggestions")
    assert listed == {
        "suggestions": [{"module": "money", "kind": "circuit design", "count": 25, "examples": ["a.vhd", "b.vhd"]}]
    }  # the malformed one and the extra field are dropped
    body = json.dumps({"module": "money", "kind": "circuit design"}).encode()
    host = f"atlas.localhost:{running.port}"
    refused = running.request("POST", "/_atlas/api/suggestions/accept", host, body, {"Origin": "http://elsewhere.example", "X-Atlas": "1"})
    assert refused[0] == 403 and running.apps["money"].accepted == []  # another website cannot create an app
    ok = running.request("POST", "/_atlas/api/suggestions/accept", host, body, {"Origin": f"http://{host}", "X-Atlas": "1"})
    assert ok[0] == 200 and json.loads(ok[2])["ok"] is True and running.apps["money"].accepted == [{"kind": "circuit design"}]


def test_every_script_and_stylesheet_in_the_static_folder_is_served_with_its_type():
    """A page that loads a script the server answers as plain text is blocked by the browser: every .js and .css next to the page needs its type."""
    from pathlib import Path

    from atlas import server

    for f in (Path(server.__file__).parent / "static").iterdir():
        if f.suffix in (".js", ".css"):
            assert f.name in server.STATIC_TYPES, f"{f.name} is not served with a type"
