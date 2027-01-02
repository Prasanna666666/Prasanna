"""Bank downloads (QIF, OFX) and Apple Health exports (export.xml, export.zip) are read as documents: one block per transaction or
record, every citation an exact span, and a file that is not the expected format is refused. Synthetic data only."""

import io
import zipfile

import pytest

from atlas_core.document_formats import EXTRACTORS, ExtractionError

QIF = b"!Type:Bank\nD10/03/26\nT-4.50\nPTea shop\n^\nD11/03/26\nT-20.00\nPCafe\n^\n"
OFX = (
    b"<OFX><BANKTRANLIST><STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261003<TRNAMT>-4.50<NAME>Tea shop</STMTTRN>"
    b"<STMTTRN><TRNAMT>-20.00<NAME>Cafe</STMTTRN></BANKTRANLIST></OFX>"
)
HEALTH = (
    b'<?xml version="1.0"?><HealthData><Record type="HKQuantityTypeIdentifierBodyMass" unit="kg" value="71.2" '
    b'startDate="2026-10-01 08:00:00 +0000"/><Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="32" '
    b'durationUnit="min" startDate="2026-10-02 07:00:00 +0000"/></HealthData>'
)


def _spans(result):
    return [result.text[a:b] for a, b in result.blocks]


def test_each_qif_transaction_is_one_exact_block():
    assert _spans(EXTRACTORS[".qif"].extract(QIF)) == ["!Type:Bank\nD10/03/26\nT-4.50\nPTea shop\n", "D11/03/26\nT-20.00\nPCafe\n"]


def test_each_ofx_transaction_is_one_exact_block():
    spans = _spans(EXTRACTORS[".ofx"].extract(OFX))
    assert len(spans) == 2 and "Tea shop" in spans[0] and "Cafe" in spans[1] and "Tea shop" not in spans[1]


def test_a_health_export_xml_gives_one_block_per_record_and_workout():
    spans = _spans(EXTRACTORS[".xml"].extract(HEALTH))
    assert spans == [
        "2026-10-01 08:00:00 +0000 Body Mass 71.2 kg",
        "2026-10-02 07:00:00 +0000 Workout Running 32 min",
    ]


def test_a_health_export_zip_is_read_through_its_export_xml():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("apple_health_export/export.xml", HEALTH)
    assert len(_spans(EXTRACTORS[".zip"].extract(buffer.getvalue()))) == 2


@pytest.mark.parametrize(
    "suffix,data,reason",
    [
        (".xml", b"<!DOCTYPE HealthData [<!ENTITY a 'b'>]><HealthData/>", "corrupt"),  # entity expansion is refused
        (".xml", b"<html><body>not health</body></html>", "unsupported_format"),
        (".xml", b"<HealthData></HealthData>", "corrupt"),  # no records
        (".qif", b"\n\n^\n", "corrupt"),
        (".ofx", b"<OFX></OFX>", "corrupt"),
        (".zip", b"PK\x03\x04 not really a zip", "corrupt"),
    ],
)
def test_a_wrong_or_unsafe_file_is_refused_with_its_reason(suffix, data, reason):
    with pytest.raises(ExtractionError) as refused:
        EXTRACTORS[suffix].extract(data)
    assert refused.value.reason == reason


def test_a_zip_without_an_apple_health_export_is_unsupported():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("notes.txt", b"hello")
    with pytest.raises(ExtractionError) as refused:
        EXTRACTORS[".zip"].extract(buffer.getvalue())
    assert refused.value.reason == "unsupported_format"


def test_the_formats_are_sandboxed_binary_formats_for_xml_and_zip():
    from atlas_core import document_worker

    assert {".xml", ".zip"} <= document_worker.BINARY_FORMATS


def test_a_health_export_is_found_by_a_search_for_its_words(tmp_path):
    import sys

    sys.path.insert(0, "tests")
    from test_ask_workforce import DomainWorld

    world = DomainWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    (world.docs / "export.xml").write_bytes(HEALTH)
    (world.docs / "march.qif").write_bytes(QIF)
    core = world.build()
    world.enable(core, "documents")
    index = core.indexes["documents"]
    index.scan()
    index.run(10)
    try:
        assert any("Body Mass" in hit["text"] for hit in index.search("documents", "body mass"))
        assert any("Tea shop" in hit["text"] for hit in index.search("documents", "tea shop"))
    finally:
        world.close()
