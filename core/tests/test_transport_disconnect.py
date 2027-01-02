"""A client that disconnects mid-stream ends the reply quietly: no traceback, and the connection is marked closed."""

from __future__ import annotations

import io

from atlas_core.api import Response
from atlas_core.transport import LocalHandler


class _BrokenWriter(io.BytesIO):
    def write(self, data: bytes) -> int:  # the peer closed after the first chunk
        if self.getvalue():
            raise BrokenPipeError(32, "Broken pipe")
        return super().write(data)


def _handler(stream_chunks):
    handler = LocalHandler.__new__(LocalHandler)
    handler.wfile = _BrokenWriter()
    handler.sent = []
    handler.send_response = lambda status: handler.sent.append(("status", status))
    handler.send_header = lambda key, value: handler.sent.append((key, value))
    handler.end_headers = lambda: None
    handler.close_connection = False
    response = Response(200, {}, b"", stream=iter(stream_chunks))
    return handler, response


def test_mid_stream_disconnect_is_swallowed_and_connection_closed():
    handler, response = _handler([b"first", b"second"])
    handler._reply(response)  # must not raise
    assert handler.close_connection is True
    assert handler.wfile.getvalue() == b"first"
