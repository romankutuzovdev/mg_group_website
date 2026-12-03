# Empty new UK dismantle maps

**Goal:** Newly added cars start with blank UK dismantle quantities, packing and notes; all existing cars keep their current maps, including implicit legacy template quantities.

**User instruction:** «сделай английскую карту пустую когда добавляют сразу старых клинетов уже не трогай».

**Implementation:** Keep the existing part list and template JSON. Add a private per-deal `dismantle_template_defaults` SQLite flag: migration defaults existing rows to 1; `create_deal` explicitly inserts 0. Use the flag consistently when rendering unsaved fields, saving the first field of a row, and copying maps. No frontend or API DTO change, no backfill of customer map cells, and no edits to historical map values or timestamps.

**Stack:** Python/FastAPI, SQLite, existing Next.js cabinet, openpyxl export.

**Checks:**

- [x] Failing regressions for a new UK car belonging to an existing client, first note/packing save, Excel export, and a new USA car switched to UK.
- [x] Legacy schema migration preserves untouched, partially filled, completed and explicitly cleared UK maps; repeated initialization preserves both policies and business rows.
- [x] Copying a legacy source retains its effective default quantities; copying a new partial source retains blank untouched fields.
- [x] Implement the private flag and shared fallback-value helper in `api/app/services/cabinet_store.py`; adapt legacy-specific copy fixtures.
- [x] Run focused tests and the full API suite; request read-only review of the diff. 38 focused and 284 total API tests passed; read-only review found no actionable issues.
- [ ] Before VPS update, make a consistent cabinet backup and capture old-map outputs plus business-row fingerprints.
- [ ] Deploy only backend code, restart API, compare old map outputs and rows, and verify a newly created UK map on an isolated copy of the live cabinet database.

**Deployment:** VPS `/opt/mg-group`, `mg-api.service`; preserve `.env`, `data/`, uploads, static `out/`, and Caddy config. The additive flag supports code-only rollback. Do not overwrite the live cabinet database or create test customers/cars in production.
