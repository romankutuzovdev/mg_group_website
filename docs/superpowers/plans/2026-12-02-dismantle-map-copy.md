# Copy a dismantle map from the same client's car

**Goal:** Fill a new empty dismantle map from saved data on another car belonging to the same client.

**Architecture:** Add authenticated source-list and copy endpoints to the existing cabinet API. Reuse the current map tables, matching exact yard/form variants. Validate ownership, compatibility and an empty destination inside the write transaction. Add a native select and apply button above the map.

**Tech stack:** FastAPI, SQLite, Next.js Pages Router, React, TypeScript, Tailwind.

**Spec:** Current user request: choose an already filled map from another car; each client's cars remain separate. Existing authorization and map completion rules remain authoritative.

## Constraints and review focus

- Sources belong to the destination's client, including for administrators.
- Source and destination use the same map variant; hidden rows from old variants do not count as filled content.
- Copy the effective values, including form defaults and explicit blanks; preserve the destination identity, yard code and original source. The copied map remains a draft.
- Emptiness is based on persisted visible rows, not UK form defaults. Sources may have saved rows (including cleared defaults), a comment or an explicit completion flag.
- Only empty, uncompleted destinations accept a copy. Copying produces an editable draft and sends no completion notifications.
- Authorize the destination again in the write transaction, and roll back all writes on error.
- Pending autosaves and concurrent updates cannot silently replace a filled destination.

## Steps

- [x] Add failing API/store tests in `api/tests/test_dismantle_copy.py`: isolation, exact variants, content, identity, locking, invalid inputs, stale permissions and rollback.
- [x] Add request/source models in `api/app/models/cabinet.py`, transactional methods in `api/app/services/cabinet_store.py`, and endpoints in `api/app/routers/cabinet.py`; make tests pass.
- [x] Add typed API calls in `lib/api/cabinet.ts` and `components/cabinet/dismantle-map-template-picker.tsx`. Integrate empty-map selection, busy guards and ownership in the existing map and cabinet page.
- [ ] Run focused and complete API checks, frontend tests, TypeScript and production static build. Review the diff for authorization and pending-save races.
- [ ] Back up VPS cabinet data and current release. Deploy source and frontend to the VPS; verify non-mutating API requests and the published build.
