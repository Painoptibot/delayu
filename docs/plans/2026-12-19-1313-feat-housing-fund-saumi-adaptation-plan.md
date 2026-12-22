---
title: Housing Fund SAUMI Adaptation - Plan
type: feat
date: 2026-12-19
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Housing Fund SAUMI Adaptation - Plan

**Target repo:** `c:\laragon\www\newsystem`

## Goal Capsule

- **Objective:** Staff of AIS UZHV see each residential house and apartment that is linked or created in the housing fund, with current facts and a history of services. Unresolved pull leftovers stay visible in the match queue. The fund is ready to return each service result or status change to SAUMI.
- **Means:** The housing fund is the hub. Modules write facts and history into fund cards. The fund pulls residential houses and apartments from SAUMI and builds outbound service/status packages. (KTD1, KTD2, KTD6)
- **Authority:** Product Contract wins on behavior. Planning Contract wins on mechanism. A unit overrides neither.
- **Stop if:** a step would invent an Oracle write, write to DELO, copy a house cadastral number into an apartment field, or create a non-residential SAUMI object in the fund.
- **Execution profile:** Local desk work. New tables follow the existing unmanaged `ensure_*` pattern. Do not run `manage.py migrate`. Do not pull live Oracle until the read account can see addresses. Do not send to SAUMI until write rights and a confirmed write path exist.
- **Finish:** Implementation is local. Production copy and a live SAUMI write stay outside this plan until those gates open.

---

## Product Contract

### Summary

Adapt AIS UZHV so the housing fund holds residential houses and apartments from SAUMI, cards show data and history from every module, and the fund prepares return packages of service results and statuses.

### Problem Frame

The housing fund currently holds 5338 houses and 26487 apartments. The SAUMI dump holds 19374 buildings with no apartment number and 71995 apartments. Those 19374 rows include standalone buildings and non-housing parts such as non-residential premises, floors, and basements. Only 70 houses and 584 apartments are linked. Pull matches existing houses, creates missing apartments only on already linked houses, and fills empty card fields. Live Oracle read sees `SM.OBJECTS`, `SM.BUILDINGS`, and `SM.PROPERTY`, and cannot read `SM.ADDRESS`. Most modules keep their own registers. The house timeline shows inspections, prescriptions, and contracts. There is no apartment card. The outbound queue stores card-field diffs plus a privatization summary and writes nothing to Oracle.

Staff need one place to see the object, its current state, and what each service did. SAUMI remains the municipal property register. AIS UZHV remains the workplace.

### Key Decisions

- **Housing fund is the exchange hub.** Modules feed the fund. The fund talks to SAUMI. (session-settled: user-directed — chosen over each module exchanging with SAUMI directly: staff work from one registry.) Governs R1, R8, R14.
- **Staff work in AIS UZHV.** SAUMI is the source and the return target, not the daily workplace. (session-settled: user-directed — chosen over working in old SAUMI: the contour is the staff system.) Governs R2.
- **No invented SAUMI write.** Packages wait until write rights and a confirmed write path exist. (session-settled: user-directed — chosen over writing Oracle independently: the current reader cannot write, and the write protocol is unconfirmed.) Governs R16, R17.
- **Only residential houses and apartments enter the fund.** Land, transport, movable property, engineering networks, and unfinished construction stay out. (session-settled: user-approved — chosen over importing the whole SAUMI property register: UZHV keeps housing.) Governs R3, R4.
- **Missing residential houses and apartments with a parseable unique address are created in the fund.** Ambiguous or unparseable rows go to the match queue. Existing cards are linked and enriched. (session-settled: user-approved — chosen over enriching only objects already in the fund: counts cannot meet otherwise.) Governs R5, R6, R7.
- **Outbound is a service result or status.** Date, decision number, file, and stop of accounting return. The full card is not rewritten into SAUMI. (session-settled: user-approved — chosen over sending card-field diffs: SAUMI records services as documents and object movements.) Governs R16, R17.

### Actors

- A1. Fund specialist. Pulls SAUMI, resolves the match queue, reads house and apartment cards.
- A2. Hire and contract specialists. Save hire, privatization, and apartment add. Need to open the resulting fund card.
- A3. Queue and social specialists. Provide housing or stop accounting. Need to open the apartment card when a premise is known.
- A4. Inspector. Records inspections, prescriptions, and court cases against a house.
- A5. Appeals and office specialists. Close an appeal that names a house or apartment.
- A6. Viewer and heads. Read cards and exchange counts. Viewers cannot pull or send.
- A7. SAUMI. Source of housing objects, current register state, and historical documents. Return target after write rights exist.

### Requirements

**Hub and scope**

- R1. The housing fund is the only UZHV register that pulls SAUMI and prepares return packages.
- R2. Staff complete housing work on AIS UZHV screens. Fund cards show SAUMI facts beside local facts.
- R3. Inbound scope is residential houses and apartments. A house is a standalone SAUMI building. An apartment is a living premise, including a row whose address has an apartment number. Non-residential premises, floors, basements, built-in rooms, building parts, and parking places stay out.
- R4. Land plots, transport, movable property, engineering networks, unfinished construction, charges, payments, and the non-housing building parts named in R3 do not enter the housing fund.

**Inbound**

- R5. A pull links a SAUMI house or apartment to the fund by SAUMI key first, then by a unique address match.
- R6. A residential SAUMI house or apartment with a parseable unique address and no fund match is created in the fund and linked.
- R7. An ambiguous address, a duplicate SAUMI key on one fund object, or an unparseable address goes to a staff match queue. The pull does not guess.
- R8. Pull writes a SAUMI snapshot on the link. Empty card fields may be filled from that snapshot. A field staff already filled stays. Address and resident count are not taken from SAUMI.
- R9. A house or apartment that disappears from the current SAUMI set, or whose SAUMI end date is filled, stays in the fund and is marked closed in SAUMI. The fund object is not deleted.
- R10. After a pull, staff see counts of linked, created, refreshed, skipped, unmatched, ambiguous, and closed objects, and can open each leftover row.

**Cards and history**

- R11. The house card shows identity, SAUMI snapshot, apartments, linked module facts, and a history of fund events.
- R12. Each apartment has a card with identity, occupancy, contracts, personal account, unfit facts, SAUMI snapshot, linked module facts, and a history of fund events.
- R13. A module that changes a house or apartment writes a fund event. History on the card is that event log plus links to the originating records. Personal data beyond what the originating screen already shows is not copied onto the fund card.

**Module feed**

- R14. Hire, privatization, inspections, prescriptions, court cases, personal accounts, orphan assignment, unfit decisions, and queue provide-or-remove write into the fund when a house or apartment is known. Queue provide and accounting-stop record the premise when staff know it.
- R15. Citizens, appeals, interagency requests, and documents feed a fund card only when a house or apartment can be resolved. An appeal may record that house or apartment. Registration address alone does not create a fund link.

**Outbound**

- R16. A completed service or status change on a linked object creates one outbound package: kind, object key, date, decision number, file title, and status text. Card-field edits are not outbound packages.
- R17. Send prepares pending packages and reports that write waits for rights. `sent_at` is set only after a confirmed write. An unlinked result stays on the card and in an unlinked-result list. Staff are told.

**Access and safety**

- R18. Roles that produce a fund event can open, in view mode, a house or apartment card already linked to a record they can open. Fund, viewer, and head roles may open fund cards. Those department roles cannot edit the fund, pull, match, or send. Cards opened by department roles show occupancy and history without tenant names or personal-account numbers.
- R19. Pull does not enqueue outbound packages. A second pull of the same SAUMI key refreshes the snapshot and does not create a second fund object.

### Key Flows

- F1. Pull housing objects
  - **Trigger:** A1 starts pull on the exchange screen.
  - **Actors:** A1, A7
  - **Steps:** Read the current housing set. Classify house or apartment. Skip non-residential. Link, create, or enqueue a match row. Refresh snapshots. Fill empty card fields. Mark missing SAUMI objects closed.
  - **Outcome:** Fund counts move toward the SAUMI housing set. Leftovers are visible. Covers R3–R10, R19.
- F2. Resolve a match row
  - **Trigger:** A1 opens a leftover pull row.
  - **Actors:** A1
  - **Steps:** Link to an existing fund object, create a new fund object, or skip with a reason.
  - **Outcome:** The SAUMI key is linked or explicitly skipped. Covers R7, R10.
- F3. Module result lands on a card
  - **Trigger:** A2–A5 save a result that names a house or apartment.
  - **Actors:** A2, A3, A4, A5
  - **Steps:** The module writes its own record, then the hub writes occupancy or status when needed and appends a fund event. A linked object queues an outbound package. An unlinked object records an unlinked notice.
  - **Outcome:** The house or apartment card shows the new fact and history row. Covers R11–R16.
- F4. Prepare return
  - **Trigger:** A1 starts send.
  - **Actors:** A1, A7
  - **Steps:** Collect pending packages. Show the write-blocked reason. Leave `sent_at` empty.
  - **Outcome:** Packages stay pending. Nothing is written to Oracle. Covers R16, R17.

### Acceptance Examples

- AE1. Covers R5, R6. Given a dump house with a unique address and no fund house, when pull runs, then a fund house is created, linked, and empty floors, year, area, and cadastral may be filled.
- AE2. Covers R7. Given two fund houses with the same street and house identity, when pull sees one SAUMI house for that identity, then neither house is linked and a match row is created.
- AE3. Covers R8. Given a linked house whose area is already filled, when pull brings a different SAUMI area, then the card area stays and the snapshot stores the SAUMI area.
- AE4. Covers R12, R14. Given a privatization contract on an apartment, when the result is saved, then the apartment card shows the contract, occupancy, history row, and outbound package or unlinked notice.
- AE5. Covers R14, R16. Given a queue case removed with a known apartment, when the case is saved, then the apartment history shows stop of accounting and a package is queued if the apartment is linked.
- AE6. Covers R16, R17. Given a staff edit of house floors, when the card is saved, then no outbound package is created. Given send with pending service packages, then written count stays 0 and packages remain pending.
- AE7. Covers R3, R4. Given a SAUMI land plot, transport row, non-residential premise, floor, or basement, when pull runs, then no fund house or apartment is created.
- AE8. Covers R18. Given a contract specialist, when they open an apartment card from a privatization result, then the card opens in view mode, tenant names stay hidden, and pull, edit, match, and send remain unavailable.

### Success Criteria

- After a full dump pull on a copy of local data, every residential dump house and apartment is linked, created, skipped as non-housing, or listed in the match queue. Silent unmatched rows are gone.
- A staff member can open any fund apartment and see current occupancy, contracts, SAUMI key, and history.
- Outbound pending rows are service or status packages. Card-field diffs are absent from that list.
- Send still writes 0 rows to Oracle.

### Scope Boundaries

- Private fund stays a separate register.
- Property-contour SAUMI screens and the property Oracle reader stay separate.
- Live Oracle write, DELO write, MPA download, geocode, and Rosreestr fill are outside this plan.
- Personal-data import from SAUMI subjects (`privates`, `organisations`) is outside this plan.
- Charges, payments, and obligations stay in SAUMI.

#### Deferred to Follow-Up Work

- Confirmed SAUMI write path and write account, after rights exist.
- Live Oracle pull of apartments, after `SM.ADDRESS` or an equivalent address source is readable.
- Dictionary names for SAUMI document types and movement types. The dump has type ids and no dictionary tables.
- Production file copy, after the production host answers.

### Dependencies

- Local dump schema `saumi_raw` with `buildings`, `address`, `saumi_objects_line`, `documents`, `docsets`, `docset_members`, `moveperiods`, `movesets`, `moveitems`.
- Existing unmanaged SAUMI link and change storage.
- Address parser `parse_house_address` and unique `(subsystem, address_key)` on houses.
- Unique `(building, number)` on apartments.

### Sources

- `delayu/services/uzhv_fund_hub.py` — current pull, create-apartment-only-on-linked-house, send counts pending rows.
- `delayu/services/uzhv_saumi.py` — reader tables, empty-field fill, privatization queue, card-field change recorder.
- `delayu/signals_uzhv_saumi.py` — card edits currently become outbound diffs.
- `delayu/services/uzhv_timeline.py` — house history is computed and incomplete.
- `delayu/models_uzhv.py` — fund, contract, inspection, court, SAUMI link and change models.
- `delayu/services/uzhv_roles.py` — department prefixes. Contract, queue, inspector, and appeals roles cannot open fund cards today.
- Local dump counts on 2026-12-19: buildings 91369, buildings with no apartment number 19374, standalone buildings 12820, apartments 71995, documents 335057, move items 1134961.

---

## Planning Contract

### Key Technical Decisions

- KTD1. Keep the hub in `delayu/services/uzhv_fund_hub.py`. Modules call hub receive functions. Screens do not talk to SAUMI. (session-settled hub decision, Governs R1.)
- KTD2. First full load uses the local dump. House address text comes from `saumi_objects_line` field 6 when filled, otherwise from the parenthetical street and house in the object name. Empty `address.official_addr` is not the create address. Live Oracle pull stays house-link only until addresses are readable. Apartment create from live Oracle waits on that grant. Governs R3, R5, R6.
- KTD3. Create missing houses through the same address-key uniqueness the fund already uses. Liter does not create a second fund house. A create that would collide with an existing `address_key`, or several SAUMI houses that share one key, becomes a match row. Governs R6, R7.
- KTD4. Persist fund history in an unmanaged event table. House and apartment cards read that log. The current computed house timeline remains a fallback until events exist for old records. Governs R11–R13.
- KTD5. Add an apartment card route. The house card keeps the apartment table and links to the apartment card. Governs R12.
- KTD6. Replace outbound card-field diffs with a package record: kind, link, source module, source id, date, number, file title, status text, payload. After packages exist, stop recording card-field diffs and stop reading `UzhvSaumiChange` on the exchange screen and house card. Governs R16.
- KTD7. Store optional `building` and `premise` on court cases and appeals. Keep court `check_address` as the text fallback. Exact address equality is not the lasting link. Governs R14, R15.
- KTD8. Add an optional provided premise on the queue case. Queue cases feed the fund when that premise is set: housing provided, or accounting stopped for a provided apartment. A queue case with no premise writes no fund event. Governs R14.
- KTD9. New tables and columns are unmanaged or added by `ensure_*` on request, matching current UZHV schema practice. Governs all units that add storage.
- KTD10. Conflict rule: SAUMI snapshot is always stored; staff-filled card fields win; empty card fields may take parseable SAUMI values, except address and resident count, which are never taken from SAUMI. Governs R8.
- KTD11. Grant only the house-detail, apartment-card, and building-modal view routes to contract, queue, social, inspector, orphan, and appeals roles, and only for an object linked to a record those roles can open. Hide and reject fund edits. Do not grant pull, match, or send. Governs R18.
- KTD12. Historical SAUMI documents and movements are an inbound history set on the linked object. Cards show document number, date, type id, and movement type id. Explanation text, subject keys, personal-account fields, and file bytes stay out. They do not rewrite local service records. Dictionary names stay ids until a dictionary dump exists. Join history through the stored object key on the link.
- KTD13. Parent a dump apartment by `buildings.basebuilding` when that parent is a residential house. If the parent is empty, points at a non-house, or two apartments share one number under the same parent, write a match row and do not create. Governs R5, R6, R7.

### High-Level Technical Design

Hub topology:

```mermaid
flowchart TB
  modules[UZHV modules] --> hub[Fund hub]
  hub --> cards[House and apartment cards]
  hub --> events[Fund event log]
  dump[Local SAUMI dump] --> hub
  oracle[Live SAUMI read] --> hub
  hub --> packages[Outbound packages]
  packages --> wait[Write waits for rights]
```

Pull decision:

```mermaid
flowchart TB
  row[SAUMI housing row] -->   residential{Residential house or apartment?}
  residential -->|no| skip[Skip]
  residential -->|yes| key{SAUMI key already linked?}
  key -->|yes| refresh[Refresh snapshot]
  key -->|no| addr{Unique address match and free key?}
  addr -->|yes| link[Link existing fund object]
  addr -->|ambiguous, unparseable, duplicate, or collision| queue[Match queue]
  addr -->|no match and parseable unique| create[Create fund object and link]
```

Outbound package states:

```mermaid
stateDiagram-v2
  [*] --> Pending: service or status on a linked object
  [*] --> Unlinked: service or status on an unlinked object
  Pending --> Pending: same result saved again
  Unlinked --> Pending: SAUMI link appears
  Pending --> Pending: send without write rights
  Pending --> Sent: confirmed write path later
```

Card data sets:

```mermaid
flowchart LR
  identity[Identity and occupancy] --> card[House or apartment card]
  snapshot[SAUMI snapshot] --> card
  saumiHist[SAUMI documents and movements] --> card
  modules[Module facts] --> card
  events[Fund events] --> card
```

### Data Model

Existing objects stay. New storage is additive.

| Object | Role | Key facts |
|---|---|---|
| `MunicipalBuilding` | Fund house | address, address_key, cadastral, floors, year, area, condition, residents, program flags |
| `MunicipalPremise` | Fund apartment | building, number, area, rooms, status, unfit facts |
| `UzhvSaumiLink` | SAUMI identity | kind, saumi_key, object_key, snapshot, pulled_at, plus closed flag and last-seen pull |
| `UzhvFundEvent` | Card history | subsystem, building, optional premise, source module, source id, kind, title, happened_at, actor |
| `UzhvSaumiMatch` | Pull leftovers | saumi_key, kind, seen address, reason, candidate ids, resolution |
| `UzhvSaumiPackage` | Outbound unit | link, kind, source module, source id, happened_on, decision_number, file_title, status_text, payload, sent_at |
| `HousingCourtCase` | Court | add optional building and premise |
| `HousingAppeal` | Appeal | add optional building and premise |
| `HousingQueueCase` | Queue case | add optional provided premise |

`UzhvSaumiPackage.kind` values: `privatization_result`, `hire_status`, `accounting_stop`, `unfit_decision`, `occupancy_status`.

`UzhvSaumiMatch.reason` values: `ambiguous_address`, `unparseable_address`, `duplicate_key`, `address_key_collision`.

`UzhvFundEvent.kind` values follow the source: pull, card_fill, contract, privatization, inspection, prescription, court, account, orphan, unfit, queue, appeal, saumi_history.

### Data Sets

**Inbound set H — houses.** Dump: standalone buildings from `buildings`, `address`, and `saumi_objects_line`. Address text is line field 6 when filled, otherwise the parenthetical street and house in the object name. Live: `BUILDINGS` join `OBJECTS` by current reader rules, residential filter on. Fields: SAUMI building id, object id, composed address, cadastral, floors, years, areas, apartment count, utilities, exists dates, do-not-live, change date and document.

**Inbound set A — apartments.** Dump: living premises, including rows whose address has an apartment number. Parent house is `buildings.basebuilding` when that parent is a residential house. Live: blocked until addresses are readable. Fields: SAUMI building id, object id, apartment number, area, living area, cadastral, exists dates.

**Inbound set S — current register state.** `EXISTS_END`, `EXISTS_SINCE`, `DO_NOT_LIVE`, latest open `moveperiods` for the object, movement type id, share, state id. This set marks closed or unfit. It does not delete fund rows.

**Inbound set D — SAUMI history.** `documents` joined through `docset_members`, `docsets`, `moveperiods`, `movesets`, `moveitems.object_id`, matched to the link object key. Fields: document id, type id, number, date, movement type id, object id. Explanation text, subject keys, personal-account fields, and file bytes stay out.

**Inbound set X — excluded.** `grounds`, `transport`, `property`, `enginf`, `unconstr`, `charges`, `payments`, `paydocs`, `obligations`, `privates`, `organisations`, and dump buildings named as non-residential premises, floors, basements, built-in rooms, building parts, or parking places.

**Card set C-house.** Local identity, filled or empty card fields, SAUMI snapshot, apartment counts, linked module facts, fund events, SAUMI history for the house object.

**Card set C-apartment.** Number, area, rooms, occupancy, unfit, personal account, contracts, SAUMI snapshot, fund events, SAUMI history for the apartment object.

**Outbound set P — packages.** One row per completed service or status on a linked object. Payload is date, number, file title, status text, and source ids. No address, floors, year, or area rewrite.

### Receive Rules

1. Read set H, then set A, then set S, then set D for linked keys.
2. Skip set X and any house or apartment that fails the residential rule.
3. Prefer an existing link by `(subsystem, kind, saumi_key)`.
4. Else match a house by address key or unique identity. Match an apartment by `basebuilding` parent plus apartment number.
5. Else create when the composed address parses and the key is free.
6. Else write a match row for ambiguous address, unparseable address, duplicate key, or address-key collision.
7. Store snapshot. Fill only empty parseable card fields. Do not fill address or resident count from SAUMI.
8. Import set D as SAUMI history events. Do not create local contracts from those documents in this plan.
9. Mark unseen or ended SAUMI keys closed on the link.
10. Do not enqueue outbound packages during pull.

### Send Rules

1. A package is created only from a completed service or status whose kind is one of `privatization_result`, `hire_status`, `accounting_stop`, `unfit_decision`, or `occupancy_status`. A court or appeal result that changes housing status or stops accounting uses `occupancy_status` or `accounting_stop`. Inspections and prescriptions stay fund history.
2. If the object has no SAUMI link, store the result on the card, list it as unlinked, and do not invent a key.
3. A repeated save of the same source id updates the unsent package.
4. Card-field edits do not create packages.
5. Send lists pending packages and returns written = 0 until write rights and a confirmed path exist.
6. A later write, when confirmed, sends set P only. It does not send set C or card diffs.
7. After a confirmed write, set `sent_at`. A failed write leaves the package pending and records the error text without secrets.

### Module Assessment

| Module | Link today | Feed the fund | Card and history | Outbound |
|---|---|---|---|---|
| Fund | House and apartment | Pull and send | House card exists. Apartment card missing | Exchange screen |
| Hire contracts | Premise FK | Occupancy already | House lists contracts | Status package when hire starts or ends |
| Privatization | Premise FK | Apartment, occupancy, queue | Result fields exist. No order-number fields | Result package |
| Inspections | Optional house FK | Event on save | House timeline and fund events | None |
| Prescriptions | Via inspection | Event on save | House timeline and fund events | None |
| Court | Address text | Optional house or apartment link | Count by exact address today | `occupancy_status` or `accounting_stop` only when housing status changes |
| Personal accounts | Premise 1:1 | None | Account screen | None |
| Queue cases | Citizen only | Optional provided premise | Case timeline | Accounting stop when the provided premise is set |
| Citizens | Registration text | None | Citizen card | None |
| Appeals | Citizen and case | Optional house or apartment | Appeal card | `occupancy_status` or `accounting_stop` only when housing status changes |
| Orphans | Assigned premise | None | Orphan card | Occupancy or status when assigned |
| Unfit register | Premise flags | None | Unfit list | Unfit decision package |
| Documents / MPA | Text citation | Event when a house or apartment resolves | House shows matched files | None |
| Interagency | Case and citizen | Event when a house or apartment resolves | Request card | None in this plan |
| Private fund | Own address | None | Separate list | Out of scope |

### Assumptions

- The local dump remains the first full-load source until live address read exists.
- `address_key` uniqueness is the create guard for houses. Liter stays on the address line and does not create a second fund house.
- Dump name prefixes on 2026-12-19 for buildings with no apartment number: standalone 12820, non-residential premise 4288, floor 588, built-in room 528, basement 367, living premise 317, other parts and parking the rest.
- Line address text is filled on 3837 of those 19374 rows. `official_addr` is filled on 4.
- Apartment numbers longer than 32 characters go to the match queue.
- Inspection and prescription stay fund history and do not become SAUMI packages in this plan.
- Court becomes a SAUMI package only when the saved result changes housing status or stops accounting.
- Document type ids 2112 and 742 are privatization-related in current evidence. Other type ids stay unlabeled until dictionaries exist.
- Local proof uses tests that do not need django_db, plus the browser loop. django_db setup currently fails on the missing `fias_id` column.

### Sequencing

1. Storage and package model.
2. Inbound sets, create, match queue.
3. Cards, events, apartment card.
4. Module feeds.
5. Exchange screen, roles, reconciliation counts.

### Risks

- Creating about 14000 missing houses and 45000 missing apartments is a large local write. Run it as one pull with a visible progress result, and keep match leftovers instead of forcing bad addresses.
- Dump addresses and fund addresses still match weakly: cadastral on fund houses is empty, so cadastral cannot be the first key.
- Live reader without `SM.ADDRESS` cannot create houses from Oracle. A live pull before that grant would refresh links and miss new objects.
- Importing SAUMI history can attach the wrong object if `moveitems.object_id` is joined to the wrong key. Join through the stored `object_key` on the link.
- Department roles that gain card view must not gain fund edit, pull, match, or send, and must not browse unrelated cards.
- The current live house reader stops at 30000 rows. A later live pull needs an unbounded scan after address read exists.

---

## Implementation Units

### U1. Fund exchange storage

- **Goal:** Add event, match, and package storage, and the court link columns, without Django migrate.
- **Requirements:** R7, R11–R13, R16, R17. KTD4, KTD6, KTD7, KTD9.
- **Dependencies:** none
- **Files:** `delayu/models_uzhv.py`, `delayu/services/uzhv_fund_hub.py`, `delayu/services/uzhv_saumi.py`, `delayu/tests/test_uzhv_fund_hub.py`
- **Approach:**
  1. Add unmanaged models for fund events, match rows, and outbound packages.
  2. Extend the SAUMI link with closed and last-seen fields.
  3. Add optional court, appeal, and queue premise fields through the same ensure path.
  4. Create missing tables on first hub use, as `ensure_saumi_storage` already does.
- **Patterns to follow:** `ensure_saumi_storage` and `managed = False` on `UzhvSaumiLink`.
- **Test scenarios:**
  - First hub call creates the new tables when they are absent.
  - A second call does not recreate or drop them.
  - A package row stores kind, source id, date, number, and file title.
- **Verification:** Storage exists after one exchange-screen open. Existing link and change tables remain readable.

### U2. Inbound housing sets and residential filter

- **Goal:** Read sets H, A, S, and D from the dump, compose house addresses, parent apartments by `basebuilding`, and keep set X out.
- **Requirements:** R3, R4, R9. KTD2, KTD12.
- **Dependencies:** U1
- **Files:** `delayu/services/uzhv_fund_hub.py`, `delayu/services/uzhv_saumi.py`, `delayu/tests/test_uzhv_saumi.py`, `delayu/tests/test_uzhv_fund_hub.py`
- **Approach:**
  1. Classify dump buildings by object-name prefix and apartment number, per R3.
  2. Compose house address text by KTD2. Parent apartments by KTD13.
  3. Read current state and history joins for linked object keys. History rows store number and date only.
  4. Keep live Oracle pull on the current house reader until addresses are readable.
- **Execution note:** Characterize current dump house and apartment queries before changing create behavior.
- **Test scenarios:**
  - A dump row with an apartment number is classified as an apartment of its `basebuilding` parent when that parent is a residential house.
  - A non-residential premise, floor, basement, land, transport, or property row is absent from sets H and A.
  - A house with `exists_end` filled is present in set S as closed.
  - History join returns document number and date for a known object key. A non-empty explanation is not stored.
- **Verification:** Set H contains standalone houses after the residential rule. Set A contains living premises with a resolved parent or a match row. Non-housing prefixes are absent.

### U3. Pull, create, and match queue

- **Goal:** Link or create each residential house and apartment that has a parseable unique address, and list ambiguous, unparseable, duplicate, and colliding leftovers in the match queue.
- **Requirements:** R5–R10, R19. KTD2, KTD3, KTD10.
- **Dependencies:** U2
- **Files:** `delayu/services/uzhv_fund_hub.py`, `delayu/uzhv/fund.py`, `delayu/templates/platform/uzhv/fund_exchange.html`, `delayu/tests/test_uzhv_fund_hub.py`
- **Approach:**
  1. Change pull so an unmatched parseable house is created, then its apartments are created.
  2. Write match rows for ambiguous, unparseable, duplicate, and colliding addresses.
  3. Fill empty card fields with the current parsers. Keep staff-filled fields. Do not fill address or resident count from SAUMI.
  4. Mark closed links. Show a loading state during pull, then the R10 count set, or an error if pull fails.
  5. Put the match queue on the exchange screen. Each leftover row shows SAUMI key, kind, seen address, reason, and candidate fund objects. Link picks a candidate or a fund lookup result. Create is offered only after staff supply a parseable unique address. Skip requires a reason.
- **Test scenarios:**
  - Covers AE1. Unique new dump house creates one fund house and its apartments.
  - Covers AE2. Two fund houses with the same identity produce a match row and no auto-link.
  - Covers AE3. Filled card area stays. Snapshot stores the SAUMI area.
  - Covers AE7. A non-residential row creates nothing.
  - A second pull of the same key refreshes and does not create a second house.
  - Pull does not insert outbound packages.
- **Verification:** After pull, every dump housing row is linked, created, skipped, or listed. The exchange screen shows those counts.

### U4. House card, apartment card, and history

- **Goal:** Staff can open a house or apartment and see data sets C-house or C-apartment.
- **Requirements:** R2, R11–R13. KTD4, KTD5, KTD12.
- **Dependencies:** U1, U3
- **Files:** `delayu/uzhv/fund.py`, `delayu/urls_uzhv.py`, `delayu/views_uzhv.py`, `delayu/templates/platform/uzhv/building_detail.html`, `delayu/templates/platform/uzhv/premise_detail.html`, `delayu/templates/platform/uzhv/_timeline.html`, `delayu/services/uzhv_timeline.py`, `delayu/tests/test_uzhv_fund_cards.py`
- **Approach:**
  1. Add a read-only apartment card and link it from the house apartment table.
  2. Show SAUMI snapshot, current state, closed-in-SAUMI mark, and SAUMI history number and date on both cards.
  3. Render fund events newest first. Keep the old computed house timeline for records that have no events yet.
  4. Copy CSS to both asset trees and bump the stylesheet version if card styles change.
- **Test scenarios:**
  - An apartment card shows number, status, contracts, account, SAUMI key, and events.
  - A house card shows apartments, inspections, contracts, and events.
  - SAUMI history rows show document number and date, not subject names or explanation text.
  - A closed SAUMI link shows the closed mark and keeps the fund object on the card.
  - A viewer can open both cards and cannot edit.
- **Verification:** Open one linked house and one apartment in the browser. Confirm snapshot, history, and apartment navigation.

### U5. Module feeds into the fund

- **Goal:** Each in-scope module writes a fund event, and occupancy or status when the module already owns that fact.
- **Requirements:** R13–R15. KTD1, KTD7, KTD8.
- **Dependencies:** U4
- **Files:** `delayu/services/uzhv_fund_hub.py`, `delayu/services/uzhv_journal.py`, `delayu/services/uzhv_contracts.py`, `delayu/uzhv/contracts.py`, `delayu/uzhv/inspections.py`, `delayu/uzhv/court.py`, `delayu/uzhv/cases.py`, `delayu/uzhv/appeals.py`, `delayu/uzhv/families.py`, `delayu/uzhv/interagency.py`, `delayu/uzhv/documents.py`, `delayu/services/uzhv_personal_account.py`, `delayu/tests/test_uzhv_fund_hub.py`
- **Approach:**
  1. Replace placeholder inspection and court receives with event writes. Court save stores the resolved house or apartment when the address matches uniquely.
  2. Hire and privatization keep occupancy sync and also write events.
  3. Queue provide or remove writes an event and accounting-stop fact when the provided premise is set.
  4. Personal account, orphan assignment, unfit save, prescription save, and an appeal, interagency request, or document with a resolved house or apartment write events.
  5. Citizen registration address alone writes nothing.
  6. Each producing result that names a house or apartment links to the house or apartment card in view mode.
- **Test scenarios:**
  - Covers AE4. Privatization contract writes occupancy, event, and package or unlinked notice.
  - Covers AE5. Queue removal with a known apartment writes history and a package when linked.
  - Inspection save writes a house event and no SAUMI package.
  - Prescription save writes a house event and no SAUMI package.
  - Court save with a unique fund address stores the house link.
  - Appeal with no recorded house or apartment writes no fund event.
  - Interagency request or document with no resolved object writes no fund event.
- **Verification:** Save one record in each feeding module and confirm the house or apartment history row.

### U6. Outbound packages and send rules

- **Goal:** Pending return rows are service or status packages. Send still writes nothing to Oracle.
- **Requirements:** R16, R17. KTD6.
- **Dependencies:** U1, U5
- **Files:** `delayu/services/uzhv_fund_hub.py`, `delayu/services/uzhv_saumi.py`, `delayu/signals_uzhv_saumi.py`, `delayu/uzhv/fund.py`, `delayu/templates/platform/uzhv/fund_exchange.html`, `delayu/templates/platform/uzhv/building_detail.html`, `delayu/tests/test_uzhv_fund_hub.py`
- **Approach:**
  1. Create packages from privatization result, hire status, accounting stop, unfit decision, and occupancy status.
  2. Stop recording card-field diffs and stop showing `UzhvSaumiChange` as SAUMI packages.
  3. List unlinked results on the exchange screen.
  4. Keep send as prepare-only. Do not add an Oracle insert.
- **Test scenarios:**
  - Covers AE6. Floor edit creates no package. Send returns written 0.
  - A second save of the same privatization result updates the unsent package.
  - An unlinked privatization result appears in the unlinked list and on the apartment card.
  - Pull of a linked house does not create a package.
- **Verification:** Exchange screen pending list shows package kinds. No Oracle write occurs.

### U7. Roles, reconciliation, and staff loop

- **Goal:** Producing roles can open fund cards. Fund staff can finish pull leftovers.
- **Requirements:** R10, R18.
- **Dependencies:** U3, U4, U6
- **Files:** `delayu/services/uzhv_roles.py`, `delayu/uzhv/fund.py`, `delayu/templates/platform/uzhv/fund_exchange.html`, `delayu/tests/test_uzhv_roles.py`, `delayu/tests/test_uzhv_fund_hub.py`
- **Approach:**
  1. Grant exact view routes for house detail, apartment card, and building modal to contract, queue, social, inspector, orphan, and appeals roles, only for an object linked to a record they can open.
  2. Deny those roles fund edit, premise create, pull, match, and send. Hide tenant names and personal-account numbers on cards they open.
  3. Show reconciliation counts: fund houses, fund apartments, linked, created, closed, match queue, unlinked results, pending packages.
- **Test scenarios:**
  - Covers AE8. Contract specialist opens the linked apartment card, cannot see tenant names, and cannot edit, pull, match, or send.
  - Queue specialist opens the apartment card after a provide action that recorded the premise.
  - Inspector can open the house named on an inspection and cannot open an unrelated house card.
  - Fund specialist can resolve a match row.
  - Viewer sees counts and cannot send.
- **Verification:** Role tests cover the new prefixes. Exchange screen shows reconciliation counts after pull.

---

## Verification Contract

- Matching, residential filter, empty-field fill, and package shape: `delayu/tests/test_uzhv_saumi.py` and `delayu/tests/test_uzhv_fund_hub.py`, using tests that do not need django_db.
- Role view routes: `delayu/tests/test_uzhv_roles.py`.
- Do not use `manage.py migrate` as a test setup step. Local django_db setup currently fails on the missing `fias_id` column.
- Apartment place and card behavior are proved in the browser loop when django_db cannot start.
- Browser check on the local server: exchange pull result, match queue, house card, apartment card, one privatization result, one send attempt.
- Do not click geocode, Rosreestr, or MPA buttons during that check.
- Do not run a live Oracle pull unless the read password is supplied for that run and address read is confirmed.

---

## Definition of Done

- R1–R19 hold on local data.
- Dump pull leaves no silent unmatched residential house or apartment.
- House and apartment cards show data and history.
- In-scope modules write fund events when a house or apartment is known.
- Outbound pending rows are service or status packages.
- Send writes 0 rows to Oracle.
- Abandoned experimental pull or write code is removed.
- CSS changes, if any, exist in both `src/assets` and `staticfiles`, with a bumped version.

---

## Appendix

### Current counts used by this plan

| Set | Count |
|---|---|
| Fund houses | 5338 |
| Fund apartments | 26487 |
| Dump buildings with no apartment number | 19374 |
| Dump standalone buildings | 12820 |
| Dump apartments | 71995 |
| Linked houses after last hub pull | 70 |
| Linked apartments after last hub pull | 584 |
| Dump houses with do-not-live | 496 |
| Dump houses with exists_end | 787 |
| Dump apartments with exists_end | 17 |
| Live OBJECTS / BUILDINGS / PROPERTY | 245499 / 91369 / 94834 |

### Open implementation notes

- Exact SAUMI write statements stay unwritten until the write path is confirmed.
- Document and movement type names stay ids until dictionaries are available.
- Live apartment pull stays blocked while `SM.ADDRESS` is unreadable.
