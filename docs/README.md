# Documentation index

## Atlas / Project Genesis — canonical current documentation

The evolved Atlas product and target are specified in [Project Genesis](genesis/README.md). Start there. Its authorities are:
- [Product requirements](genesis/PRD.md)
- [UI/UX specification](genesis/UI_UX_SPECIFICATION.md)
- [Target architecture and sole roadmap](genesis/TARGET_ARCHITECTURE.md)
- [Use-case and integration register](genesis/USE_CASE_REGISTER.md)
- [Decision register](genesis/DECISIONS.md)
- [Low-level design](genesis/LOW_LEVEL_DESIGN.md)
- [Memory, knowledge and privacy](genesis/MEMORY_PRIVACY_KNOWLEDGE.md)
- [Ingestion pipeline](genesis/INGESTION_PIPELINE.md)
- [Intelligence and performance](genesis/INTELLIGENCE_AND_PERFORMANCE.md)
- [Internet and network policy](genesis/INTERNET_AND_NETWORK_POLICY.md)
- [Delivery protocol](genesis/DELIVERY_PROTOCOL.md)
- [Current acceptance register (sole live approval counts)](genesis/ACCEPTANCE_TEST_MATRIX.md)
- [Requirements (single source of truth)](REQUIREMENTS.md)
- [Branch-history reconciliation](genesis/BRANCH_HISTORY_RECONCILIATION.md)

## Historical implementation and review evidence

Other files in this directory (including legacy requirements/design, review trackers, screenshots, test reports and deployment reviews) are historical evidence from earlier implementation/review phases. They are not competing current product specifications unless a canonical Genesis document explicitly incorporates them.

Historical approval receipts are preserved in Git history, and only current matching receipts remain in the active sign-off file. Where a legacy record remains relevant, link it from the appropriate canonical document and state whether it is current, historical or superseded. Code and executable tests establish current implementation behaviour; Genesis documents establish intended product behaviour.

## Legacy records

`docs/legacy/` holds the reports and checklists for the removed Docker/Ollama stack and the Mac app removed on 20 Dec 2026 (test coverage matrix, defect and comment trackers, deployment reviews, decisions log, data locations). They are superseded; see `REQUIREMENTS.md` and `genesis/`. Native Mac, iPhone and iPad clients were restored in scope on 24 Dec 2026 (see [genesis/DECISIONS.md](genesis/DECISIONS.md), status line at the top).
