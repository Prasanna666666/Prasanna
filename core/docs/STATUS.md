# Status counts

These counts describe the tree this file is committed in (every change up to and including this commit).
Regenerate with `python3 scripts/status_counts.py` before each commit. Commit history: `git log -- core/docs/STATUS.md`.

| Count | Number | Note |
|---|---:|---|
| Requirements (register criteria) | 232 | 217 in scope |
| Designs (UI spec sections) | 14 | `docs/genesis/UI_UX_SPECIFICATION.md` |
| Tests (test functions, whole core) | 2779 | counted, not run |
| Tests run: website modules | 113 | 112 pass, 0 fail, 1 skip (run now) |
| Tests run: full core suite | — | Full core suite on tree f78cd036 (run 9 min 30 s, started before the device-guard fix in 0bb1ca9a): 4122 passed, 1 failed (tests/test_devices.py internet-binding guard, since fixed in 0bb1ca9a; test_devices.py now passes 11/11), 20 skipped. EXIT 1. |
| Features (website) | 20 | listed below |

Website features:
1. Document search (all words on one line, size and type limits)
2. Document upload (.txt, .md, .pdf, .docx; 20 MB limit)
3. Sign-in link and local-only server (127.0.0.1)
4. Photo search by file name
5. Photo filter by date
6. Photo filter by file type
7. Photo place from GPS (nearest city)
8. Words written inside pictures (OCR)
9. Visual guess (ranked, CLIP)
10. Duplicate photos (same bytes)
11. Events (same day and place)
12. Albums by folder
13. Owner labels and label filter
14. Photo library: full scan with progress and stop
15. Library summary (counts, years, types, places)
16. Proposed albums (proposals only)
17. Query language (AND, OR, groups, -exclude, phrases, word*)
18. Mail search on the website: words, sort, date, sender and attachment filters
19. Mail drafts (encrypted, kept inside Atlas)
20. Mail review and approved send (each send once, exact message shown)
