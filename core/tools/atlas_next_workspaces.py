"""Owner-only local project and recovery routes; called after existing website session checks."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import atlas_host_recovery_web as host_status
import atlas_host_web as host
import atlas_projects_web as projects
import atlas_recovery_web as recovery


def get(handler: Any, path: str, query: dict[str, list[str]]) -> bool:
    """Route a GET request for the next workspaces, returning True when it was handled."""
    if path == host.ROUTE:
        observed = handler.site.host_contact.record(host_status.observe(handler.site.core_link))
        handler._send(200, host.page(observed, handler.site.host_plan))
    elif path == recovery.ROUTE:
        handler._send(200, recovery.get(handler.site.core_link, handler.site.recovery_verification))
    elif path == projects.ROUTE:
        handler._send(
            200,
            projects.page(
                handler.site.core_link,
                datetime.now().astimezone().date(),
                query.get("view", ["local"])[0],
                offset=query.get("offset", [""])[0],
                focus=query.get("focus", [""])[0],
            ),
        )
    else:
        return False
    return True


def post(handler: Any, path: str, read_form) -> bool:
    """Route a POST request for the next workspaces, returning True when it was handled."""
    if path == host.DOWNLOAD:
        reply = host.download(handler.site.host_plan)
        handler._send(reply.status, reply.body, reply.kind, reply.headers)
    elif path == recovery.VERIFY:
        status, body = recovery.verify(handler.site.core_link, handler.site.recovery_verification)
        handler._send(status, body)
    elif path in projects.POSTS:
        try:
            form = read_form(handler, projects.MAX_FORM)
        except ValueError:
            handler._send(400, b"The project form is too large or not valid.", "text/plain")
            return True
        handler._send(200, projects.handle(path, form, handler.site.core_link, datetime.now().astimezone().date()))
    else:
        return False
    return True
