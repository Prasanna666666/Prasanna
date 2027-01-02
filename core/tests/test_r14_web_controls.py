"""R14 comment 7994730146, item 1 (FIN-03): the Finance page's bank statement import control.
Synthetic data only. The website posts one signed Core call to /v1/finance/bank-statement; these tests use a fake `post`
and never a real Core. They check the form, the validation before the call, the receipt counts and the no-echo rule."""

import base64
import io
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_finance_web as finance_web
import atlas_web
from atlas_finance_web import finance_page, handle

TODAY = date(2026, 12, 23)
STATEMENT_PATH = "/finance/bank-statement"
CORE_PATH = "/v1/finance/bank-statement"
ACCOUNT = "ACCT-5550123"
CSV = b"Date,Description,Amount\n2026-11-02,Corner Bakery,-4.50\n2026-11-03,Salary,1500.00\n"
SUMMARY = {"state": "ready", "currency": "EUR", "transaction_count": 2, "computed_by_code": True}


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _form(**overrides) -> dict[str, str]:
    form = {"format": "csv", "account": "main", "currency": "EUR", "date_order": "iso", "content_base64": _b64(CSV)}
    form.update(overrides)
    return form


class Core:
    def __init__(self, answer=None):
        self.calls = []
        self.answer = answer

    def post(self, path, body):
        self.calls.append((path, body))
        return self.answer

    def fetch(self, path):
        return SUMMARY if path == "/v1/finance/summary" else None


class _FakeHandler:
    """The two attributes multipart_parts reads from a request handler."""

    def __init__(self, headers: dict[str, str], body: bytes) -> None:
        self.headers = headers
        self.rfile = io.BytesIO(body)


def _receipt(added=2, already=0, skipped=()):
    return {"rows": added + already + len(skipped), "added": added, "already_saved": already, "skipped": list(skipped)}


def test_the_statement_route_is_a_website_post_path_and_a_signed_core_post_path():
    assert STATEMENT_PATH in finance_web.POST_PATHS
    assert CORE_PATH in atlas_core_link.POST_PATHS


def test_the_finance_page_shows_an_upload_and_paste_control_that_posts_to_the_statement_route():
    page = finance_page(SUMMARY, can_write=True).decode("utf-8")
    assert f"action='{STATEMENT_PATH}'" in page
    assert "enctype='multipart/form-data'" in page
    assert "type='file'" in page and "name='file'" in page
    assert "name='paste'" in page
    assert "name='format'" in page and "value='csv'" in page and "value='ofx'" in page


def test_the_statement_control_is_not_shown_without_a_write_connection():
    page = finance_page(SUMMARY, can_write=False).decode("utf-8")
    assert STATEMENT_PATH not in page


def test_a_valid_statement_is_one_core_call_with_the_exact_body_and_shows_the_counts():
    core = Core(_receipt(added=2, already=0))
    status, page = handle(STATEMENT_PATH, _form(), core.post, core.fetch, TODAY)
    assert status == 200
    assert core.calls == [(CORE_PATH, {"format": "csv", "content_base64": _b64(CSV), "account": "main", "currency": "EUR", "date_order": "iso"})]
    text = page.decode("utf-8")
    assert "Added: 2" in text
    assert "Already saved: 0" in text
    assert "Skipped: 0" in text


def test_already_saved_and_skipped_rows_are_counted_with_a_reason_and_line():
    skipped = [{"line": 3, "code": "bad_date"}, {"line": 5, "code": "future_date"}, {"line": 7, "code": "bad_amount"}]
    core = Core(_receipt(added=4, already=1, skipped=skipped))
    _, page = handle(STATEMENT_PATH, _form(), core.post, core.fetch, TODAY)
    text = page.decode("utf-8")
    assert "Added: 4" in text and "Already saved: 1" in text and "Skipped: 3" in text
    assert "line 3: the date was not recognised" in text
    assert "line 5: the date is in the future" in text
    assert "line 7: the amount was not recognised" in text


def test_an_unknown_skip_code_is_shown_as_not_understood_not_echoed():
    core = Core(_receipt(added=0, skipped=[{"line": 2, "code": "something_new"}]))
    _, page = handle(STATEMENT_PATH, _form(), core.post, core.fetch, TODAY)
    text = page.decode("utf-8")
    assert "line 2: the row was not understood" in text
    assert "something_new" not in text


def test_the_receipt_never_echoes_the_account_label_or_the_statement_content():
    core = Core(_receipt(added=2))
    _, page = handle(STATEMENT_PATH, _form(account=ACCOUNT), core.post, core.fetch, TODAY)
    text = page.decode("utf-8")
    assert ACCOUNT not in text
    assert "Corner Bakery" not in text
    assert "1500.00" not in text


def test_an_invalid_format_or_account_is_refused_before_any_core_call():
    core = Core(_receipt())
    for bad in (_form(format="pdf"), _form(account="has space"), _form(currency="euro"), _form(date_order="ymd")):
        _, page = handle(STATEMENT_PATH, bad, core.post, core.fetch, TODAY)
        assert "nothing was saved" in page.decode("utf-8").lower()
    assert core.calls == []


def test_an_empty_or_oversized_statement_is_refused_before_any_core_call():
    core = Core(_receipt())
    for content in ("", _b64(b"x" * (finance_web.MAX_STATEMENT_BYTES + 1)), "not base64!"):
        _, page = handle(STATEMENT_PATH, _form(content_base64=content), core.post, core.fetch, TODAY)
        assert "nothing was saved" in page.decode("utf-8").lower()
    assert core.calls == []


def test_the_statement_limit_matches_the_core_request_limit():
    # The Core's OwnerBankStatementImport caps content_base64 at 49152 characters (48 KiB).
    assert len(_b64(b"x" * finance_web.MAX_STATEMENT_BYTES)) <= 49152
    assert finance_web.MAX_STATEMENT_BYTES == 36 * 1024


def test_a_refused_core_answer_is_reported_as_not_saved_with_no_counts():
    core = Core(None)
    _, page = handle(STATEMENT_PATH, _form(), core.post, core.fetch, TODAY)
    text = page.decode("utf-8")
    assert "Not saved" in text
    assert "Added:" not in text


def test_a_core_answer_missing_the_counts_is_not_shown_as_saved():
    core = Core({"added": 1})
    _, page = handle(STATEMENT_PATH, _form(), core.post, core.fetch, TODAY)
    assert "Added:" not in page.decode("utf-8")


def test_the_web_layer_reads_an_uploaded_file_or_the_pasted_text_as_bytes():
    boundary = "xBOUNDARYx"
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="format"\r\n\r\ncsv\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="s.csv"\r\nContent-Type: text/csv\r\n\r\n'
        ).encode()
        + CSV
        + f"\r\n--{boundary}--\r\n".encode()
    )

    handler = _FakeHandler({"Content-Length": str(len(body)), "Content-Type": f"multipart/form-data; boundary={boundary}"}, body)
    parts = atlas_web.multipart_parts(handler, 64 * 1024)
    assert parts["file"] == CSV
    assert parts["format"] == b"csv"


def test_the_web_layer_refuses_a_statement_body_larger_than_its_limit():
    handler = _FakeHandler({"Content-Length": str(atlas_web.STATEMENT_UPLOAD_LIMIT + 1), "Content-Type": "multipart/form-data; boundary=x"}, b"")
    try:
        atlas_web.multipart_parts(handler, atlas_web.STATEMENT_UPLOAD_LIMIT)
    except ValueError:
        return
    raise AssertionError("an oversized statement body must be refused")
