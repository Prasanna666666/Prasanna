"""The "Web and app tasks" page: UC-061 (a task in the local browser) and UC-062 (a task in one chosen editor window).

Both are off until the owner starts Atlas with `ATLAS_BROWSER_TASKS=1` / `ATLAS_DESKTOP_TASKS=1`; the browser also needs the Core's
public-research setting on. The page is behind the website's sign-in cookie (SameSite=Strict) and Host check, like every other page.

The plan comes from the installed local model through the Core (POST /v1/task-plan) and, when there is no model or its plan is not accepted,
from labelled fixed rules over the fields the owner filled in. Either way the same checks apply. Sending a form and every desktop click or type waits for the owner's approval
of the exact payload through this website's Action Gateway. Tasks are held in memory and are gone when Atlas stops."""

from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import time
from collections.abc import Callable, Mapping
from html import escape
from typing import Any
from urllib.parse import urlsplit

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

from atlas_core.actions import ActionGateway
from atlas_core.browser import Browser, BrowserSession, register_browser_actions
from atlas_core.browser_engine import WorkerBrowser
from atlas_core.browser_task import MAX_SOURCES, BrowserTask
from atlas_core.desktop_actions import DesktopDriver, register_desktop_actions
from atlas_core.desktop_bridge import MAX_SESSION_SECONDS, DesktopSession, mac_windows
from atlas_core.desktop_task import SUPPORTED_APPS, DesktopTask
from atlas_core.egress import Denied, _resolve, resolve_public_addresses

ROUTE = "/do"
BROWSER_SWITCH, DESKTOP_SWITCH = "ATLAS_BROWSER_TASKS", "ATLAS_DESKTOP_TASKS"
CONTROLS = ("approve", "stop", "takeover", "handback")
POST_PATHS = frozenset(f"{ROUTE}/{kind}/{verb}" for kind in ("browser", "desktop") for verb in ("start", *CONTROLS))
MAX_FORM_BYTES = 32_768
RESEARCH_PATH, CONNECTORS_PATH = "/v1/settings/public-research", "/v1/connectors"
DNS_SECONDS = 5.0
_BOUND = re.compile(r"\b(?:under|below|at most|less than|no more than)\s*[£$€]?\s*(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE)


def _e(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def _public_address(host: str) -> str | None:
    """The address to pin for a host, or None unless it resolves only to public addresses."""
    try:
        return str(resolve_public_addresses(host, _resolve, time.monotonic() + DNS_SECONDS)[0])
    except (Denied, OSError, ValueError, IndexError):
        return None


def _engine(hosts: frozenset[str], pins: Mapping[str, str]) -> Browser:
    return WorkerBrowser(hosts, ["https"], pins=dict(pins))


def _pairs(text: str) -> dict[str, str]:
    """`name = value` lines. A selector may itself hold `=`, so the split is at the last ` = `."""
    found = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        name, mark, value = line.rpartition(" = ") if " = " in line else line.partition("=")
        if not mark or not name.strip() or not value.strip():
            raise ValueError("each line must be written as name = value")
        found[name.strip()] = value.strip()
    return found


def fixed_browser_plan(task: str, pages: list[str], terms: list[str], form: dict[str, Any] | None) -> str:
    """Without a local model: exactly the owner's pages, labels and form. The one rule read from the words is "under N" on a price."""
    plan: dict[str, Any] = {"sources": pages, "terms": terms}
    bound = _BOUND.search(task)
    price = next((t for t in terms if t.casefold() == "price"), None)
    if bound and price:
        plan["constraints"] = [{"label": price, "max": float(bound.group(1).replace(",", ""))}]
    if form:
        plan["form"] = form
    return json.dumps(plan)


def core_plan(link: Any, body: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """The Core's checked plan from the installed model, or None; and the words that tell the owner where the plan came from."""
    ask = getattr(link, "task_plan", None)
    reply = ask(body) if ask is not None else None
    state = reply.get("state") if isinstance(reply, dict) else None
    if state == "planned":
        return reply, "local model"
    return None, "fixed rules (the model's plan was not accepted)" if state == "not_planned" else "fixed rules"


def connector_named(link: Any, task: str) -> str | None:
    """A connected app with read access that the task names, from the Core's connector hub list. None when there is none."""
    reply = link.fetch(CONNECTORS_PATH) if link is not None else None
    listed = reply.get("connectors") if isinstance(reply, dict) else None
    words = task.casefold()
    for app in listed if isinstance(listed, list) else []:
        if app.get("state") == "connected" and app.get("permitted_reads"):
            for name in (app.get("title"), app.get("id")):
                if name and re.search(rf"(?<!\w){re.escape(str(name).casefold())}(?!\w)", words):
                    return str(app.get("title") or app.get("id"))
    return None


class _Web:
    """One browser task and the thread that is working on it."""

    def __init__(self, task: BrowserTask, browser: Browser, gateway: ActionGateway, planner: list[str]) -> None:
        self.task, self.browser, self.gateway, self.planner = task, browser, gateway, planner
        self.thread: threading.Thread | None = None

    def busy(self) -> bool:
        """Return True while the background work thread is alive."""
        return self.thread is not None and self.thread.is_alive()

    def work(self, call: Callable[[], Any]) -> None:
        """Run a call in a background thread and keep its errors contained."""

        def guarded() -> None:
            try:
                call()
            except Exception:  # noqa: BLE001 - shown as a plain state, never page or error text
                with self.task._lock:  # the BrowserTask transitions' lock: a Stop or a sent draft that landed meanwhile is kept
                    if self.task.state not in ("cancelled", "submitted"):
                        self.task.state, self.task.code = "failed", "browser_unavailable"

        self.thread = threading.Thread(target=guarded, daemon=True)
        self.thread.start()

    def close(self) -> None:
        """Cancel the running task and wait briefly for its thread to finish."""
        self.task.cancel()
        if self.thread is not None:
            self.thread.join(timeout=5)
        close = getattr(self.browser, "close", None)
        if callable(close):
            close()


class Tasks:
    """This website's browser and desktop tasks. Every outside seam is a parameter so tests can use synthetic ones."""

    def __init__(
        self,
        *,
        browser_on: bool = False,
        desktop_on: bool = False,
        make_browser: Callable[[frozenset[str], Mapping[str, str]], Browser] = _engine,
        address_of: Callable[[str], str | None] = _public_address,
        schemes: frozenset[str] = frozenset({"https"}),
        driver: DesktopDriver | None = None,
        lister: Callable[[], list[dict[str, str]]] = mac_windows,
    ) -> None:
        self.browser_on, self.desktop_on = browser_on, desktop_on
        self._make_browser, self._address_of, self._schemes = make_browser, address_of, schemes
        self._driver, self._lister = driver, lister
        self._lock = threading.RLock()  # the busy check and the start of a browser task are one step under this lock
        self.web: _Web | None = None
        self.desktop: tuple[DesktopTask, ActionGateway, list[str]] | None = None

    @classmethod
    def from_environment(cls) -> Tasks:
        """Build the task set from the browser and desktop environment switches."""
        return cls(browser_on=os.environ.get(BROWSER_SWITCH) == "1", desktop_on=os.environ.get(DESKTOP_SWITCH) == "1")

    def close(self) -> None:
        """Close the web session if one is open."""
        if self.web is not None:
            self.web.close()
            self.web = None
        if self.desktop is not None:
            self.desktop[0].stop()

    def research_on(self, link: Any) -> bool:
        """Both gates: this website's switch and the Core's public-research setting."""
        if not self.browser_on or link is None:
            return False
        state = link.fetch(RESEARCH_PATH)
        return bool(state and state.get("enabled"))

    # -- the owner's moves -----------------------------------------------------------------------------------------------------------------

    def handle(self, path: str, form: dict[str, str], site: Any) -> bytes:
        """Handle a task action post, running work one at a time except for stop and take over."""
        kind, verb = path.removeprefix(ROUTE + "/").split("/", 1)
        # Stop and take control never wait behind a step or a start that is still running.
        with contextlib.nullcontext() if verb in ("stop", "takeover") else self._lock:
            if kind == "browser":
                notice = self._start_browser(form, site) if verb == "start" else self._browser_control(verb, form)
            else:
                notice = self._start_desktop(form, site) if verb == "start" else self._desktop_control(verb, form)
        return self.page(site, notice)

    def _pins(self, urls: list[str]) -> dict[str, str] | str:
        """The owner's hosts, each with its checked public address, or why nothing may be opened."""
        pins: dict[str, str] = {}
        for url in urls:
            try:
                parts = urlsplit(url)
                host = parts.hostname or ""
            except ValueError:
                return "Each page must be a full https address; nothing was opened."
            if not host or parts.scheme not in self._schemes:
                return "Each page must be a full https address; nothing was opened."
            if (address := self._address_of(host)) is None:
                return f"{host} is not a public website; nothing was opened."
            pins[host] = address
        return pins

    def _start_browser(self, form: dict[str, str], site: Any) -> str:
        """Check that no browser task is running and start one, as one step: a second start gets a refusal, never a second task."""
        with self._lock:
            return self._start_browser_locked(form, site)

    def _start_browser_locked(self, form: dict[str, str], site: Any) -> str:  # noqa: PLR0911 - one return per refusal
        if not self.research_on(site.core_link):
            return "Browser tasks are off; nothing was opened."
        if self.web is not None and self.web.busy():
            return "A browser task is still working. Stop it first."
        task = " ".join(form.get("task", "").split())
        pages = [line.strip() for line in form.get("pages", "").splitlines() if line.strip()]
        terms = [t.strip() for t in form.get("terms", "").split(",") if t.strip()]
        try:
            facts = _pairs(form.get("facts", ""))
            fields = _pairs(form.get("form_fields", ""))
        except ValueError as error:
            return f"{error}; nothing was opened."
        form_url, control = form.get("form_url", "").strip(), form.get("form_button", "").strip()
        draft = {"url": form_url, "control": control, "fields": fields} if form_url or control or fields else None
        if not task or not 1 <= len(pages) <= MAX_SOURCES:
            return f"Say what to do and list 1 to {MAX_SOURCES} pages; nothing was opened."
        urls = [*pages, *([form_url] if form_url else [])]
        pins = self._pins(urls)
        if isinstance(pins, str):
            return pins
        hosts = frozenset(pins)
        source = ["fixed rules"]
        body: dict[str, Any] = {"kind": "browser", "task": task, "pages": pages, "terms": terms, "fact_names": sorted(facts)}
        if draft:
            body["form"] = {**draft, "fields": [{"selector": k, "fact": v} for k, v in draft["fields"].items()]}

        def planner(_prompt: str) -> str:
            reply, source[0] = core_plan(site.core_link, body)
            if reply is None:
                return fixed_browser_plan(task, pages, terms, draft)
            plan = {key: reply[key] for key in ("sources", "terms", "constraints")}
            if (chosen := reply.get("form")) is not None:
                plan["form"] = {**chosen, "fields": {item["selector"]: item["fact"] for item in chosen["fields"]}}
            return json.dumps(plan)

        try:
            browser = self._make_browser(hosts, pins)
        except Exception:  # noqa: BLE001 - no browser on this computer
            return "The local browser could not start on this computer."
        gateway, session = ActionGateway(), BrowserSession(browser)
        register_browser_actions(gateway, session)
        anyway = form.get("browser_anyway") == "yes"
        try:
            job = BrowserTask(
                task,
                planner=planner,
                browser=browser,
                gateway=gateway,
                session=session,
                allowed_hosts=hosts,
                enabled=lambda: self.research_on(site.core_link),
                facts=facts,
                connector_for=lambda text: None if anyway else connector_named(site.core_link, text),
                owner_urls=frozenset(urls),
                schemes=self._schemes,
            )
        except ValueError as error:
            return f"{error}; nothing was opened."
        if self.web is not None:
            self.web.close()
        self.web = _Web(job, browser, gateway, source)
        self.web.work(job.run)
        return "Started."

    def _browser_control(self, verb: str, form: dict[str, str]) -> str:  # noqa: PLR0911 - one return per outcome
        web = self.web
        if web is None:
            return "There is no browser task."
        job = web.task
        if verb == "stop":
            job.cancel()
            return "Stopped. Nothing more will be opened or sent."
        if verb == "takeover":
            job.take_over()
            return "You have control. Atlas will not use its browser until you hand back."
        if web.busy():
            return "Atlas is still finishing the current page. Try again in a moment."
        if verb == "handback":
            job.hand_back()
            if job.state == "ready":
                web.work(job.run)
            return "Handed back."
        approval = form.get("approval", "")
        if job.state != "review" or job.draft is None or approval != job.draft["approval_id"]:
            return "That review is no longer current; nothing was sent."
        if not web.gateway.grant(approval, by_owner=True):
            return "That approval has expired; nothing was sent. Start the task again."
        web.work(lambda: job.send_draft(approval))
        return "Approved. Sending exactly what you reviewed."

    def _start_desktop(self, form: dict[str, str], site: Any) -> str:
        if not self.desktop_on:
            return "Desktop tasks are off; nothing was touched."
        if form.get("allow") != "yes":
            return "Tick the box to allow a desktop session; nothing was touched."
        task = " ".join(form.get("task", "").split())
        app, window = form.get("app", ""), form.get("window", "").strip()
        text, button = form.get("text", "").replace("\r\n", "\n"), form.get("button", "").strip()
        steps = [{"action": "type", "text": text}] if text.strip() else []
        steps += [{"action": "click", "button": button}] if button else []
        if not steps and getattr(site.core_link, "task_plan", None) is None:
            return "Give the text to type or the button to press; nothing was touched."
        source = ["fixed rules"]

        def planner(_prompt: str) -> str:
            reply, source[0] = core_plan(site.core_link, {"kind": "desktop", "task": task, "app": app, "text": text, "button": button})
            if reply is None:
                return json.dumps({"steps": steps})
            keys = {"type": "text", "click": "button"}
            return json.dumps({"steps": [{"action": s["action"], keys[s["action"]]: s["value"]} for s in reply["steps"]]})

        session = DesktopSession(self._lister)
        try:
            minutes = int(form.get("minutes", "5"))
            session.enable([{"app": app, "window": window}], ttl=min(minutes * 60, MAX_SESSION_SECONDS))
            gateway = ActionGateway()
            register_desktop_actions(gateway, self._driver, lister=self._lister, session=session)
            job = DesktopTask(task, app, window, planner=planner, gateway=gateway, session=session, lister=self._lister)
        except ValueError as error:
            return f"{error}; nothing was touched."
        if self.desktop is not None:
            self.desktop[0].stop()
        self.desktop = (job, gateway, source)
        job.run()
        return "Desktop session started."

    def _desktop_control(self, verb: str, form: dict[str, str]) -> str:
        if self.desktop is None:
            return "There is no desktop task."
        job, gateway, _planner = self.desktop
        if verb == "stop":
            job.stop()
            return "Stopped. The desktop session has ended."
        if verb == "takeover":
            job.take_over()
            return "You have control. The session is paused."
        if verb == "handback":
            job.hand_back()
            job.run()
            return "Handed back."
        pending = job.status()["pending"]
        approval = form.get("approval", "")
        if pending is None or approval != pending["approval_id"] or not gateway.grant(approval, by_owner=True):
            return "That approval is no longer current; nothing was done."
        job.run(approval)
        return "Approved."

    # -- the page ----------------------------------------------------------------------------------------------------------------------------

    def page(self, site: Any, notice: str = "") -> bytes:
        """Render the tasks page with its browser and desktop sections."""
        status = f"<p role='status'>{_e(notice)}</p>" if notice else ""
        refresh = f"<p><a href='{ROUTE}'>Refresh</a> to see the latest progress.</p>" if self.web is not None and self.web.busy() else ""
        body = self._browser_section(site) + self._desktop_section()
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Atlas web and app tasks</title><style>{_CSS}</style></head><body>{open_shell('do')}"
            f"<h1>Web and app tasks</h1>{status}{refresh}{body}{close_shell()}</body></html>"
        ).encode()

    def _browser_section(self, site: Any) -> str:
        head = "<h2>In the local browser</h2>"
        if not self.browser_on:
            return f"{head}<p>Off. Start Atlas with <code>{BROWSER_SWITCH}=1</code> to use it.</p>"
        current = "" if self.web is None else self._web_status(self.web)
        if not self.research_on(site.core_link):
            return f"{head}{current}<p>Off. Connect the Core and turn the Internet on from Home to use it.</p>"
        return (
            f"{head}{current}<form method='post' action='{ROUTE}/browser/start' class='card'><h3>New browser task</h3>"
            "<p><label>What should Atlas do?<br><textarea name='task' rows='2' cols='70' maxlength='1000' required></textarea></label></p>"
            "<p><label>Pages to read, one https address a line<br><textarea name='pages' rows='3' cols='70' required></textarea></label></p>"
            "<p><label>Things to look for, separated by commas <input name='terms' size='50' placeholder='Price, Warranty'></label></p>"
            "<details><summary>Draft a form (nothing is sent until you approve)</summary>"
            "<p><label>Form page <input name='form_url' size='60'></label></p>"
            "<p><label>Button selector <input name='form_button' size='30'></label></p>"
            "<p><label>Form fields, one <code>selector = fact name</code> a line<br><textarea name='form_fields' rows='3' cols='60'></textarea></label></p>"
            "<p><label>Your facts, one <code>fact name = value</code> a line<br><textarea name='facts' rows='3' cols='60'></textarea></label></p></details>"
            "<p><label><input type='checkbox' name='browser_anyway' value='yes'> Use the browser even if a connected app could do this</label></p>"
            "<p><button class='btn' type='submit'>Start</button></p></form>"
        )

    def _web_status(self, web: _Web) -> str:
        out = web.task.status()
        state = out["state"]
        rows = "".join(f"<li>{_e(p['step'])}: {_e(p['outcome'])}</li>" for p in out["progress"])
        sources = ""
        for source in out["sources"]:
            terms = "".join(
                f"<li>{_e(label)}: " + ("unknown" if found is None else f"{_e(found['value'])} <q>{_e(found['quote'])}</q>") + "</li>"
                for label, found in source["terms"].items()
            )
            met = next((r["meets"] for r in out["results"] if r["url"] == source["url"]), {})
            limits = "".join(f"<li>Within your limit on {_e(k)}: {_e(v)}</li>" for k, v in met.items())
            warning = "<p role='alert'>This page contains text that reads like instructions. It was ignored.</p>" if source["instruction_like"] else ""
            sources += (
                f"<section class='card'><h4><a href='{_e(source['url'])}' rel='noreferrer'>{_e(source['url'])}</a></h4>"
                f"<p>{_e(source['status'])}</p>{warning}<ul>{terms}{limits}</ul></section>"
            )
        body = (
            f"<section class='card'><h3>{_e(web.task.task)}</h3><p>State: <strong>{_e(state)}</strong> {_e(out['code'])}</p>"
            f"<p>Plan from: {_e(web.planner[0])}.</p><ol>{rows}</ol></section>{sources}"
        )
        if state == "use_connector":
            body += f"<p><a href='/connections'>{_e(out['connector'])}</a> is connected and can do this, so the browser was not used.</p>"
        draft = out["draft"]
        if draft and state == "review":
            payload = draft["exact_payload"]
            fields = "".join(f"<li>{_e(k)}: {_e(v)}</li>" for k, v in payload["fields"].items())
            sent = "".join(f"<li>{_e(k)}: {_e(v)}</li>" for k, v in payload["form"]["entries"])
            body += (
                f"<section class='card'><h3>Review before sending</h3><p>To {_e(payload['form']['action'])} ({_e(payload['form']['method'])}), "
                f"pressing {_e(payload['selector'])}.</p><p>Your values:</p><ul>{fields}</ul><p>Everything the form will send:</p><ul>{sent}</ul>"
                f"<form method='post' action='{ROUTE}/browser/approve'><input type='hidden' name='approval' value='{_e(draft['approval_id'])}'>"
                "<button class='btn' type='submit'>Approve and send exactly this</button></form></section>"
            )
        elif draft and draft["sent"]:
            body += "<p>The approved form was sent once.</p>"
        if state == "owner_control":
            body += "<p>Open the pages above in your own browser to carry on yourself.</p>" + _button("browser", "handback", "Hand back to Atlas")
        if state in ("ready", "working", "review"):
            body += _button("browser", "takeover", "Take control") + _button("browser", "stop", "Stop")
        if state in ("partial", "failed", "unavailable") and self.desktop_on:
            body += "<p>If this needs an app on this computer, you can allow a desktop session below. Nothing moves to the desktop by itself.</p>"
        return body

    def _desktop_section(self) -> str:
        head = "<h2>In an app on this computer</h2>"
        if not self.desktop_on:
            return f"{head}<p>Off. Start Atlas with <code>{DESKTOP_SWITCH}=1</code> to use it.</p>"
        current = "" if self.desktop is None else self._desktop_status(self.desktop[0], self.desktop[2])
        options = "".join(f"<option>{_e(app)}</option>" for app in SUPPORTED_APPS)
        suggested = self.web.task.task if self.web is not None and self.web.task.state in ("partial", "failed", "unavailable") else ""
        return (
            f"{head}{current}<form method='post' action='{ROUTE}/desktop/start' class='card'><h3>New desktop task</h3>"
            f"<p><label>App <select name='app'>{options}</select></label> <label>Window title <input name='window' size='30' required></label></p>"
            f"<p><label>What should Atlas do?<br><textarea name='task' rows='2' cols='70' maxlength='1000' required>{_e(suggested)}</textarea></label></p>"
            "<p><label>Text to type<br><textarea name='text' rows='3' cols='70' maxlength='500'></textarea></label></p>"
            "<p><label>Button to press afterwards <input name='button' size='20'></label></p>"
            "<p><label>Minutes <input name='minutes' type='number' min='1' max='60' value='5'></label></p>"
            "<p><label><input type='checkbox' name='allow' value='yes' required> I allow Atlas a desktop session on this one window</label></p>"
            "<p><button class='btn' type='submit'>Start session</button></p></form>"
        )

    def _desktop_status(self, job: DesktopTask, planner: list[str]) -> str:
        out = job.status()
        state = out["state"]
        done = "".join(f"<li>{_e(p['action'])} {_e(p['payload'].get('text', p['payload'].get('button')))}: {_e(p['outcome'])}</li>" for p in out["progress"])
        log = "".join(f"<li>{_e(s['action'])}: {_e(s['outcome'])}</li>" for s in out["session"]["steps"])
        body = (
            f"<section class='card'><h3>{_e(job.task)}</h3><p>{_e(out['app'])}, window {_e(out['window'])}. State: <strong>{_e(state)}</strong> "
            f"{_e(out['code'])}. Session: {_e(out['session']['state'])}. Plan from: {_e(planner[0])}.</p>"
            f"<p>Steps done: {len(out['progress'])} of {out['steps_total']}</p><ol>{done}</ol><p>Session log:</p><ul>{log}</ul></section>"
        )
        if out["pending"]:
            exact = "".join(f"<li>{_e(k)}: {_e(v)}</li>" for k, v in out["pending"]["payload"].items())
            body += (
                f"<section class='card'><h3>Approve the next step</h3><p>{_e(out['pending']['action'])}</p><ul>{exact}</ul>"
                f"<form method='post' action='{ROUTE}/desktop/approve'><input type='hidden' name='approval' value='{_e(out['pending']['approval_id'])}'>"
                "<button class='btn' type='submit'>Approve this step</button></form></section>"
            )
        if state == "owner_control":
            body += _button("desktop", "handback", "Hand back to Atlas")
        if state in ("needs_approval", "ready", "working", "owner_control"):
            body += ("" if state == "owner_control" else _button("desktop", "takeover", "Take control")) + _button("desktop", "stop", "Stop")
        return body


def _button(kind: str, verb: str, label: str) -> str:
    return f"<form method='post' action='{ROUTE}/{kind}/{verb}'><input type='hidden' name='go' value='1'><button type='submit'>{_e(label)}</button></form>"
