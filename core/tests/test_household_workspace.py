"""UC-065 and UC-066 through the website's real Handler, the signed CoreLink and a real Core: synthetic food, rooms and quotes only."""

from __future__ import annotations

import html
import http.server
import re
import sys
import threading
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_household_web
import atlas_web
import atlas_week_web
from test_operations_api import OpsWorld
from test_site_sessions import CHROMIUM

from atlas_core import household, meal_week
from atlas_core.contracts import validate
from atlas_core.errors import CoreError

TODAY = date.today()
MONDAY = TODAY - timedelta(days=TODAY.weekday())
WEEK, PROJECTS = "/v1/household/week", "/v1/household/projects"


class Web:
    """The site over a Core that can be stopped and started again on the same data folder."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.world = OpsWorld(tmp_path, memory_key="m" * 32, timezone=UTC)
        self.world.clock.now = datetime.now(UTC)
        self.docs = tmp_path / "web-docs"
        self.docs.mkdir()
        (self.docs / "synthetic-receipt.pdf").write_bytes(b"synthetic original")
        self.site = atlas_web.Site(self.docs)
        self.start()
        monkeypatch.setattr(atlas_web.Handler, "site", self.site, raising=False)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), atlas_web.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def start(self) -> None:
        self.core = self.world.build()
        self.core.start()
        self.link = atlas_core_link.CoreLink(self.world.client())
        self.site.core_link, self.site.core_fetch, self.site.core_post = self.link, self.link.fetch, self.link.post

    def restart(self) -> None:
        self.core.close()
        self.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.world.close()

    def get(self, path: str) -> str:
        return self._open(path, None)

    def post(self, path: str, **data: object) -> str:
        return self._open(path, urlencode(data).encode())

    def _open(self, path: str, data: bytes | None) -> str:
        headers = {"Cookie": f"{atlas_web.COOKIE}={self.site.token}"}
        with urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=headers), timeout=20) as response:
            return response.read().decode()

    def week(self) -> dict:
        return self.link.household(WEEK, None)["result"]

    def change(self, op: str, **data: object) -> str:
        """One change with the revision the owner's page holds now."""
        return self.post(f"/week/{op}", revision=self.week()["revision"], **data)


@pytest.fixture
def web(tmp_path, monkeypatch):
    w = Web(tmp_path, monkeypatch)
    yield w
    w.close()


def form_of(page: str, action: str, needle: str = "") -> dict[str, str]:
    """The hidden fields of the page's own form, as the owner's browser would send them."""
    for block in re.findall(rf"<form method='post' action='{action}'>(.*?)</form>", page, re.DOTALL):
        if needle in block:
            return {k: html.unescape(v) for k, v in re.findall(r"<input type='hidden' name='(\w+)' value='([^']*)'>", block)}
    raise AssertionError(f"no form {action} {needle}")


def bought_of(plan: dict, food: str) -> dict:
    return next(row for row in plan["shopping"] if row["food"] == food)


def meal_of(plan: dict, day: int, slot: str) -> dict:
    return next(m for m in plan["days"][day]["meals"] if m["slot"] == slot)


def say_vegetarian(web: Web) -> None:
    assert web.link.post("/v1/memory/remember", {"text": "I am vegetarian", "category": "preference"}) is not None


def test_a_vegetarian_week_is_proposed_changed_recorded_and_survives_a_restart(web):
    assert "Nothing yet. Tick what you do not eat" in web.get("/week")
    say_vegetarian(web)
    page = web.get("/week")
    assert "No meat" in page and "No fish" in page and "from your saved preference: “I am vegetarian”" in page
    page = web.post("/week/propose", **form_of(page, "/week/propose"), week_start=MONDAY.isoformat(), servings=2)
    assert "Your week is ready" in page and page.count("class='week-day'") == 7
    plan = web.week()
    foods = {i["food"] for d in plan["days"] for m in d["meals"] for i in m["ingredients"]}
    assert not foods & {"chicken thighs", "minced beef", "salmon fillet", "tinned tuna"} and plan["empty_meals"] == 0
    assert plan["conflicts"] == [] and plan["suitability_confirmed"] is False
    assert "Label not seen" in page and "wholewheat pasta" in plan["unknown_labels"] and "Labels not seen for" in page

    # servings and a swap change the exact shopping amounts, and only those
    dinner = meal_of(plan, 0, "dinner")
    assert dinner["recipe"] == "Tomato and lentil pasta"
    before = bought_of(plan, "wholewheat pasta")["planned"]
    web.change("servings", day=0, slot="dinner", servings=3)
    after = bought_of(web.week(), "wholewheat pasta")["planned"]
    assert int(after) - int(before) == 90
    lentils = int(bought_of(web.week(), "dried red lentils")["planned"])
    page = web.change("swap", day=0, slot="dinner", food="dried red lentils", with_food="cooked chickpeas", amount="112.5")
    assert "337.5 g</strong> cooked chickpeas <small>instead of dried red lentils" in page
    assert int(bought_of(web.week(), "dried red lentils")["planned"]) == lentils - 150
    refused = web.change("swap", day=0, slot="dinner", food="cooked chickpeas", with_food="chicken thighs", amount="100")
    assert "conflicts with a preference you gave" in refused and "chicken thighs" not in str(web.week()["days"])

    # label evidence changes what is known, in both directions, and never says "suitable"
    web.change("label", food="wholewheat pasta", source="Synthetic packet", text="Durum wheat, water")
    assert "wholewheat pasta" not in web.week()["unknown_labels"]
    page = web.change("label", food="vegetable stock", source="Synthetic packet", text="Salt, chicken fat, celery")
    assert "vegetable stock" in web.week()["conflicts"] and "Conflict on the label: chicken" in page
    assert not re.search(r"\bsafe to eat|\bsuitable for you\b", page)

    # activity exists only with approval; what happened is recorded by the owner
    unapproved = {"op": "activity", "revision": web.week()["revision"], "weekday": 0, "name": "Walk", "minutes": 30, "approved_by": "owner"}
    assert web.link.household(WEEK, unapproved) == {"code": "invalid_request"}
    assert web.link.household(WEEK, {**unapproved, "approved": False}) == {"code": "invalid_request"} and web.week()["routine"] == []
    web.change("activity", weekday=TODAY.weekday(), name="Synthetic walk", minutes=30, approved_by="practitioner", approved=1)
    page = web.get("/week")
    assert "Approved by your practitioner, as you recorded it" in page and "1 not recorded" in page
    web.post("/week/record", **form_of(page, "/week/record", "Minutes done"), minutes=25)
    web.change("eaten", day=0, slot="dinner", eaten=1)
    assert "1 of 1 planned activities done this week</strong>, 25 of 30 minutes" in web.get("/week")

    before = web.week()
    web.restart()
    assert web.week() == before and "Synthetic walk" in web.get("/week")
    assert web.world.sent == []


def test_food_at_home_reduces_the_list_and_check_offs_persist_and_reopen_when_more_is_needed(web):
    web.change("propose", week_start=MONDAY.isoformat(), servings=1)
    need = int(bought_of(web.week(), "brown rice")["planned"])
    web.change("pantry", food="Brown  Rice", unit="g", amount="50")
    row = bought_of(web.week(), "brown rice")
    assert (int(row["planned"]), row["at_home"], int(row["needed"])) == (need, "50", need - 50)
    page = web.get("/household")
    page = web.post("/household/bought", **form_of(page, "/household/bought", "value='brown rice'"))
    assert "Saved." in page and bought_of(web.week(), "brown rice")["remaining"] == "0"
    web.restart()
    assert bought_of(web.week(), "brown rice")["remaining"] == "0"
    plan = web.week()
    day = next(d["day"] for d in plan["days"] if any(i["food"] == "brown rice" for m in d["meals"] if m["slot"] == "dinner" for i in m["ingredients"]))
    web.change("servings", day=day, slot="dinner", servings=2)
    row = bought_of(web.week(), "brown rice")
    assert row["remaining"] == "75" and "already bought" in web.get("/week")
    web.change("propose", week_start=(MONDAY + timedelta(days=7)).isoformat(), servings=1)
    assert bought_of(web.week(), "brown rice")["bought"] == "0"  # last week's shopping is not assumed to be left over


def test_own_recipes_are_used_and_an_unknown_food_is_disclosed(web):
    say_vegetarian(web)
    web.change("recipe", name="Synthetic stew", slot="dinner", ingredients="mystery sauce, 40.5 ml\ncarrots, 100 g")
    assert "Check the amount" in web.change("recipe", name="Bad", slot="dinner", ingredients="carrots, some")
    web.change("propose", week_start=MONDAY.isoformat(), servings=2)
    plan = web.week()
    assert meal_of(plan, 0, "dinner")["recipe"] == "Synthetic stew" and meal_of(plan, 0, "dinner")["why"] == "own_recipe"
    assert bought_of(plan, "mystery sauce")["planned"] == "81" and "mystery sauce" in plan["unknown_labels"]


def test_a_stale_page_and_a_paired_device_change_nothing(web):
    old = web.week()["revision"]
    web.change("avoid", group_meat=1)
    assert "out of date" in web.post("/week/avoid", revision=old, group_fish=1)
    assert web.week()["avoid"] == ["meat"]
    device = atlas_core_link.CoreLink(web.world.device())
    for path in (WEEK, PROJECTS):
        assert device.household(path, None) == {"code": "forbidden"}
        assert device.household(path, {"op": "project", "revision": 0, "title": "x"}) == {"code": "forbidden"}
    assert web.link.household("/v1/tasks", None) == {"code": "connection"}
    assert web.link.household_act("calendar.send_invitation", {}, "household-" + "0" * 24) is None
    assert web.link.household(WEEK, {"op": "propose", "revision": 1.0, "week_start": MONDAY.isoformat(), "servings": 1}) == {"code": "invalid_request"}


def test_an_item_keeps_its_papers_and_dates_when_it_moves_and_the_move_can_be_undone(web):
    page = web.get("/household")
    assert "No items yet" in page
    page = web.post(
        "/household/item", **form_of(page, "/household/item"), title="Synthetic <boiler>", room="Kitchen", bought_on="2026-01-31",
        receipt_ref="synthetic-receipt.pdf", manual_ref="synthetic-manual.pdf",
        warranty_until=(TODAY + timedelta(days=20)).isoformat(), maintenance_due=(TODAY - timedelta(days=3)).isoformat(), maintenance_every_months="12",
    )  # fmt: skip
    assert "Synthetic <boiler>" not in page and "aria-label='Kitchen'" in page
    assert "href='/documents?f=synthetic-receipt.pdf'" in page and "synthetic-manual.pdf <small>(not in your documents folder)" in page
    assert "(3 days ago)</strong> Maintenance due" in page and "(in 20 days)</strong> Warranty ends" in page
    review = web.post("/household/move-review", **form_of(page, "/household/move-review"), room="Utility room")
    page = web.post("/household/move", **form_of(review, "/household/move"))
    assert "Moved to Utility room." in page and "aria-label='Utility room'" in page and "aria-label='Kitchen'" not in page
    assert "href='/documents?f=synthetic-receipt.pdf'" in page
    web.restart()
    assert "aria-label='Utility room'" in web.get("/household")
    page = web.post("/household/undo", **form_of(page, "/household/undo"))
    assert "Undone." in page and "aria-label='Kitchen'" in page
    review = web.post("/household/move-review", **form_of(page, "/household/move-review"), room="Attic")
    stale = form_of(review, "/household/move")
    page = web.post("/household/maintained", **form_of(page, "/household/maintained"), on="2026-02-28")
    assert "Next due 2027-02-28." in page
    assert "out of date" in web.post("/household/move", **stale)
    [row] = web.core.edits.in_domain("inventory")
    assert row.record.fields["location"] == "Kitchen" and row.record.fields["maintenance_last"] == "2026-02-28"
    assert (web.docs / "synthetic-receipt.pdf").read_bytes() == b"synthetic original"
    listed = atlas_core_link.CoreLink(web.world.device()).fetch("/v1/records/inventory")
    assert listed is not None and not {"receipt_ref", "manual_ref", "maintenance_due"} & set(listed["records"][0]["fields"])


def test_own_grocery_items_are_added_and_checked_off(web):
    page = web.post("/household/grocery", **form_of(web.get("/household"), "/household/grocery"), title="Synthetic soap", quantity="2 bars")
    assert "<b>Synthetic soap</b>: 2 bars" in page
    web.post("/household/grocery-done", **form_of(page, "/household/grocery-done"))
    web.restart()
    assert web.core.edits.in_domain("groceries")[0].record.fields["status"] == "bought" and "Not bought" in web.get("/household")


def test_two_sourced_quotes_are_compared_and_unknowns_stay_unknown(web):
    page = web.post("/household/project", **form_of(web.get("/household"), "/household/project"), title="Synthetic bathroom")
    quote = lambda p: form_of(p, "/household/quote")  # noqa: E731
    page = web.post(
        "/household/quote", **quote(page), supplier="Alpha Tiles", source="synthetic-receipt.pdf", currency="EUR", total_minor="1200.50",
        labour_minor="700", materials_minor="400.50", other_minor="100", tax_included="1", includes="Tiling\nWaste removal",
    )  # fmt: skip
    assert "Add a second quote to compare." in page
    page = web.post("/household/quote", **quote(page), supplier="Beta Baths", source="Synthetic letter", currency="EUR", total_minor="1100", includes="tiling")
    assert "No quote is called cheaper: the total with tax is not established for Beta Baths." in page
    state = web.link.household(PROJECTS, None)["result"]["projects"][0]
    alpha, beta = state["quotes"]
    assert alpha["comparable_total_minor"] == 120050 and alpha["adds_up"] is True
    assert beta["comparable_total_minor"] is None and {"tax_minor", "tax_included", "labour_minor", "valid_until", "source_date"} - set(beta["unknown"]) == {
        "source_date"
    }
    assert {s["item"].casefold(): [q["stance"] for q in s["quotes"]] for s in state["comparison"]["scope"]} == {
        "tiling": ["included", "included"],
        "waste removal": ["included", "not_stated"],
    }
    assert "Not stated" in page and "Unknown" in page and "date unknown" in page
    page = web.post(
        "/household/quote", **quote(page), supplier="Gamma", source="Synthetic mail", currency="EUR", total_minor="1000", tax_minor="210", tax_included="0"
    )
    page = web.post("/household/remove-quote", **form_of(page, "/household/remove-quote", beta["id"]))
    assert "Alpha Tiles has the lowest total with tax, by EUR 9.50." in page and "do not state the same work" in page
    page = web.post("/household/choose", **form_of(page, "/household/choose", alpha["id"]))
    page = web.post("/household/stage", **form_of(page, "/household/stage"), stage="chosen")
    web.restart()
    page = web.get("/household")
    assert "Your choice" in page and "<option value='chosen' selected>" in page and "does not contact, book or pay anyone" in page
    assert web.world.sent == [] and web.world.erased == []


def test_different_currencies_and_wrong_sums_are_said_not_resolved():
    base = dict.fromkeys((*household.FIGURES, *household.OPTIONAL, "source_date")) | {"includes": [], "excludes": []}
    first = {**base, "id": "quote-1", "currency": "EUR", "total_minor": 100, "tax_included": True}
    second = {**first, "id": "quote-2", "currency": "GBP", "total_minor": 90}
    assert household.compare_quotes([first, second])["not_ranked"] == "different_currencies"
    tie = household.compare_quotes([first, {**second, "currency": "EUR", "total_minor": 100}])
    assert tie["lowest"] is None and tie["difference_minor"] == 0
    parts = {"labour_minor": 50, "materials_minor": 20, "other_minor": 0}
    assert household._adds_up({**first, **parts, "tax_minor": 10}) is False and household._adds_up({**first, **parts}) is None
    assert household.comparable_total({**base, **parts, "tax_minor": 10}) == 80


def test_a_quote_whose_stated_figures_do_not_add_up_is_unresolved_and_never_called_cheapest():
    base = dict.fromkeys((*household.FIGURES, *household.OPTIONAL, "source_date")) | {"includes": [], "excludes": []}
    parts = {"labour_minor": 50, "materials_minor": 20, "other_minor": 0}
    broken = {**base, **parts, "id": "quote-1", "currency": "EUR", "total_minor": 999, "tax_minor": 10, "tax_included": True}
    cheaper = {**base, "id": "quote-2", "currency": "EUR", "total_minor": 500, "tax_included": True}
    assert household._adds_up(broken) is False and household.comparable_total(broken) is None
    result = household.compare_quotes([broken, cheaper])
    assert result["lowest"] is None and result["difference_minor"] is None and result["not_established"] == ["quote-1"]
    assert result["not_ranked"] == "total_not_established"


def test_a_quote_whose_figures_conflict_is_said_to_be_unresolved_on_the_page(web):
    page = web.post("/household/project", **form_of(web.get("/household"), "/household/project"), title="Synthetic roof")
    quote = lambda p: form_of(p, "/household/quote")  # noqa: E731
    page = web.post(
        "/household/quote", **quote(page), supplier="Alpha Roofs", source="synthetic-receipt.pdf", currency="EUR", total_minor="1200",
        labour_minor="700", materials_minor="400", other_minor="50", tax_minor="100", tax_included="1",
    )  # fmt: skip
    page = web.post("/household/quote", **quote(page), supplier="Beta Roofs", source="Synthetic letter", currency="EUR", total_minor="1300", tax_included="1")
    assert "do not add up" in page and "unresolved" in page and "Alpha Roofs" in page
    assert "has the lowest total" not in page and "Beta Roofs has the lowest" not in page
    assert "ask the supplier" not in page.casefold()
    assert "No, unresolved" in page


@pytest.mark.parametrize(
    ("words", "groups"),
    [
        ("I am vegetarian", ["fish", "meat"]),
        ("We are vegans", ["dairy", "eggs", "fish", "meat"]),
        ("I am not vegetarian", []),
        ("non-vegetarian meals please", []),
        ("No mushrooms, dairy or egg for me", ["dairy", "eggs", "mushrooms"]),
        ("I like fish", []),
    ],
)
def test_constraints_come_from_the_owners_words(words, groups):
    assert [r["group"] for r in meal_week.saved_constraints([words])] == groups


def test_every_starter_food_and_recipe_is_well_formed_and_amounts_are_exact():
    for recipe in meal_week.RECIPES:
        assert recipe["slot"] in meal_week.SLOTS and all(i["food"] in meal_week.FOODS for i in recipe["ingredients"])
    assert all(set(f["groups"]) <= set(meal_week.GROUPS) and f["unit"] in meal_week.UNITS for f in meal_week.FOODS.values())
    assert meal_week.from_milli(meal_week.to_milli("0.125") * 3) == "0.375" and meal_week.from_milli(100_000) == "100"
    with pytest.raises(CoreError):
        meal_week.to_milli("0.0001")


def test_the_week_answer_matches_its_contract_at_its_fullest():
    state = meal_week.empty()
    change = lambda **body: meal_week.change(state, body, TODAY, ["I am vegan"])  # noqa: E731
    change(op="propose", week_start=MONDAY.isoformat(), servings=20)
    change(op="activity", weekday=TODAY.weekday(), name="Walk", minutes=600, approved_by="owner", approved=True)
    change(op="record", activity_id="act-1", on=TODAY.isoformat(), done=False)
    validate("WeekPlan", meal_week.view(state, 3, ["I am vegan"]), "1.1")
    with pytest.raises(CoreError):
        change(op="record", activity_id="act-1", on=(TODAY + timedelta(days=7)).isoformat(), done=True, minutes=5)  # the future is not progress


def test_without_the_core_both_pages_say_so():
    assert b"The Core is not connected" in atlas_week_web.page(None, TODAY)
    assert b"The Core is not connected" in atlas_household_web.page(None, [], TODAY)


@pytest.mark.skipif(CHROMIUM is None, reason="chromium is not installed")
@pytest.mark.parametrize("width", [390, 1280])
def test_both_pages_pass_the_accessibility_audit_and_fit_the_screen(web, width):
    playwright = pytest.importorskip("playwright.sync_api")
    from test_atlas_web_accessibility import AUDIT

    web.change("propose", week_start=MONDAY.isoformat(), servings=2)
    web.post("/household/item", **form_of(web.get("/household"), "/household/item"), title="Synthetic lamp", room="Hall", bought_on="2026-01-31")
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM)
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.add_cookies([{"name": atlas_web.COOKIE, "value": web.site.token, "domain": "127.0.0.1", "path": "/"}])
        page = context.new_page()
        for path in ("/week", "/household"):
            page.goto(web.base + path)
            page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
            assert page.evaluate(AUDIT)["problems"] == [], path
            assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0, path
        page.goto(web.base + "/week")
        page.evaluate("document.querySelectorAll('main details').forEach(d => d.open = true)")
        page.locator("#main").first.evaluate("e => e.firstElementChild.setAttribute('data-before', '')")
        page.fill("#meal-0-dinner input[name=servings]", "4")
        page.click("#meal-0-dinner form[action='/week/servings'] button")
        page.locator("[data-before]").wait_for(state="detached")
        assert page.is_visible("#meal-0-dinner form[action='/week/servings']")  # the changed meal stays open
        browser.close()
    assert meal_of(web.week(), 0, "dinner")["servings"] == 4


def test_a_re_proposal_that_moves_past_eaten_meals_says_how_many_in_progress():
    """UC-065: the owner is told how many eaten meal records a new plan replaces; nothing is dropped without a count."""
    from datetime import date

    from atlas_core import meal_week

    state = meal_week.empty()
    start = date(2026, 12, 21)
    meal_week.propose(state, start, 2, [])
    first = next(iter(state["meals"].values()))
    first["eaten"] = True
    eaten = sum(m["eaten"] for m in state["meals"].values())
    meal_week.propose(state, date(2026, 12, 28), 2, [])
    progress = meal_week._progress(state, date(2026, 12, 28))
    assert eaten >= 1
    assert progress["eaten_replaced"] == eaten
    assert progress["log_dropped"] == 0 and progress["weeks_hidden"] == 0


def test_the_progress_card_shows_dropped_replaced_and_hidden_counts_in_the_normal_view():
    """UC-065: the disclosure counts are shown on the week page itself, not only held in the data (synthetic, fixed dates)."""
    today = date(2026, 12, 28)
    state = meal_week.empty()
    meal_week.propose(state, date(2026, 12, 21), 2, [])
    next(iter(state["meals"].values()))["eaten"] = True
    meal_week.propose(state, today, 2, [])  # one eaten meal is replaced by the new plan
    meal_week.change(state, {"op": "activity", "weekday": 0, "name": "Walk", "minutes": 20, "approved_by": "owner", "approved": True}, today, [])
    for i in range(meal_week.MAX_LOG + 1):  # nine weeks of older records, past the log limit
        on = date(2026, 1, 5) + timedelta(weeks=i % 9)
        state["log"][f"{on.isoformat()}|old-{i}"] = {"name": "Walk", "planned_minutes": 20, "done": True, "minutes": 20}
    meal_week.change(state, {"op": "record", "activity_id": "act-1", "on": today.isoformat(), "done": True, "minutes": 20}, today, [])
    html = atlas_week_web.render(meal_week.view(state, 1, []), today)
    card = html[html.index("<h2>Progress</h2>") : html.index("</section>", html.index("<h2>Progress</h2>"))]
    assert "Activity records dropped past the 1,000-record log: 2" in card
    assert "Eaten meals replaced by a new plan: 1" in card
    assert "Older weeks not shown in the history table: 2" in card
    assert "<details" not in card

    fresh = meal_week.empty()
    meal_week.propose(fresh, today, 2, [])
    card = atlas_week_web.render(meal_week.view(fresh, 1, []), today)
    assert "Activity records dropped past the 1,000-record log: 0" in card
    assert "Eaten meals replaced by a new plan: 0" in card
    assert "Older weeks not shown in the history table: 0" in card


def test_a_replaced_week_is_kept_with_its_adherence_and_can_be_reopened_without_loss():
    """UC-065 item 18: week 1 is planned, week 2 replaces it as the current plan, and week 1 is reopened with its meals and its records."""
    today = date(2026, 12, 25)
    week1, week2 = date(2026, 12, 21), date(2026, 12, 28)
    state = meal_week.empty()
    change = lambda **body: meal_week.change(state, body, today, [])  # noqa: E731
    change(op="propose", week_start=week1.isoformat(), servings=2)
    change(op="eaten", day=0, slot="dinner", eaten=True)
    eaten_meal = state["meals"]["0:dinner"]["recipe"]
    change(op="activity", weekday=0, name="Walk", minutes=30, approved_by="owner", approved=True)
    change(op="record", activity_id="act-1", on=week1.isoformat(), done=True, minutes=25)
    first = meal_week.view(state, 1, [])

    change(op="propose", week_start=week2.isoformat(), servings=1)  # week 1 is replaced as the current plan
    assert meal_week.view(state, 2, [])["week_start"] == week2.isoformat()
    assert "0:dinner" in state["meals"] and state["meals"]["0:dinner"]["eaten"] is False  # the new plan has no eaten meal yet

    change(op="reopen", week_start=week1.isoformat())  # the prior week comes back with its meals and its records
    again = meal_week.view(state, 3, [])
    assert again["week_start"] == week1.isoformat() and again["days"] == first["days"]
    assert again["days"][0]["meals"][-1]["recipe"] == eaten_meal and again["days"][0]["meals"][-1]["eaten"] is True
    assert again["progress"]["done"] == 1 and again["progress"]["done_minutes"] == 25 and again["progress"]["meals_eaten"] == 1

    change(op="reopen", week_start=week2.isoformat())  # and the next week is retrievable from the prior-week view
    assert meal_week.view(state, 4, [])["week_start"] == week2.isoformat()
    assert [p["week_start"] for p in state["archive"]] == [week1.isoformat()]  # exactly one copy of each plan

    with pytest.raises(CoreError) as missing:
        change(op="reopen", week_start=(week1 - timedelta(days=7)).isoformat())
    assert missing.value.code == "not_found" and meal_week.view(state, 5, [])["week_start"] == week2.isoformat()
    with pytest.raises(CoreError):
        change(op="reopen", week_start=week2.isoformat())  # already the current plan
