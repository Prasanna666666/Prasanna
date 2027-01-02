"""The synthetic personal-content sentinels and the test-only key, with no imports, so the artefact scanner can load them with a bare Python
(the macOS UI jobs scan their result bundles before publishing them without installing the Core). conftest re-exports them for the tests."""

from __future__ import annotations

KEY = "test-only-task-store-key-0001"
SENTINEL_QUESTION = "QUESTION-SENTINEL-what-is-the-secret-total"
SENTINEL_DOC = "DOCTEXT-SENTINEL-4471"
SENTINEL_FIN = "FINANCE-SENTINEL-8841"
SENTINEL_HEALTH = "HEALTH-SENTINEL-2207"
SENTINEL_ATTACH = "ATTACH-SENTINEL-5530"
SENTINEL_SUBJECT = "SUBJECT-SENTINEL-6612"
SENTINEL_EMAIL = "owner.sentinel@example.invalid"
SENTINEL_FILENAME = "filename-sentinel-9035.pdf"
ALL_SENTINELS = (SENTINEL_QUESTION, SENTINEL_DOC, SENTINEL_FIN, SENTINEL_HEALTH, SENTINEL_ATTACH, SENTINEL_SUBJECT, SENTINEL_EMAIL, SENTINEL_FILENAME, KEY)
