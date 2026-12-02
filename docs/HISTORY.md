# History

## Timeline

- **Origins** — clients' Pentaho `.prpt` reports ran through willowit's
  `Pentaho-reports-for-OpenERP`: an Odoo module delegating to the real Pentaho
  Reporting Classic engine on a Java report server. Functional, but a hard external
  dependency — and impossible on Odoo.sh.
- **2026-08-12 — the pure-Python fidelity port** (`PORT_CHANGES.md`): the renderer
  was rebuilt in pure Python against the Java engine as the fidelity reference,
  measured by rendering all 1,639 real client reports: RENDER-OK went from
  1435/1639 to **1582/1639 (~96.5%)**, and parse-OK == render-OK (no silent parse
  successes that fail to render). The remaining ~3.5% are a documented long tail
  (crosstabs, style-expression formulas, list-parameters, corrupt zips).
- **2026-08-21 — the per-version layout** (this repo's shape): design in
  `superpowers/specs/2026-08-21-per-version-layout-design.md`, a 13-task plan in
  `superpowers/plans/2026-08-21-per-version-layout.md`, and a **9-agent source
  survey** of the local Odoo 11–19 trees producing
  `superpowers/specs/2026-08-21-odoo-version-api-survey.md` (per-version API facts
  with file:line evidence — the document every glue decision cites).
- **2026-08-21 → 2026-08-23 — the build**: subagent-driven development, one
  implementer + one reviewer per task, every task's evidence preserved (see
  `build-log/`). Engine ported to the 3.6 floor; fixtures vendored and scrubbed;
  v19 built as the family-C reference with universal tests and the install harness;
  then v18/v17, v16/v15, v14 (family-A reference), v13/v12, v11; finally the
  acceptance matrix: **21/21 PASS** (drift, compileall per venv, engine matrix,
  nine real Odoo installs).

- **2026-09-17 — Java-server parity** (NextAsia Land, `build-log/reports/2026-09-17-nextasia-java-parity.md`):
  the Odoo 18 copy was deployed to Odoo.sh and benchmarked against the client's
  production Java server on the same database — 17 reports, 22 records, pages/text/
  ink diffed. The fixes (sub-report parameter mapping, percentage-height rows,
  details header/footer, watermark, empty report page, visibility, text-style
  inheritance, base-14 fonts, text-field numbers, inline/row band layouts, unplaced
  sub-report placement, style-expression formulas, NUMERIC scale) brought every case
  to 100% text parity; they were handed back here to engine + all nine glue folders.
  Corpus render-OK unchanged at 1582/1639; acceptance matrix re-run.

- **2026-11-30 — Odoo 20** (`build-log/reports/2026-11-30-odoo-20.md`): the playbook
  (`ADDING-A-VERSION.md`) run end to end on branch `feat/odoo-20`. A survey of the
  local odoo20 tree, appended as the "Odoo 20" section of the API survey, found the
  handler registry, views, routes and dispatch unchanged and two API changes that
  forced glue edits: `odoo.http` became a package (`content_disposition` moved to
  `odoo.http.stream`), and Binary fields now hold a `BinaryValue` (write a base64
  `str`, read `.content`). `v20/pentaho_reports` = v19 + those two fixes + one new
  test; tooling extended to 11–20 (23 matrix rows).

- **2026-11-30 — engine gaps from a v19 client (twg)**
  (`build-log/reports/2026-11-30-twg-engine-gaps.md`): switching the client's reports from
  the Java server to the native renderer exposed four gaps — `layout="row"` details rows
  (0pt tall, a black block), HTML rich-text fields printing raw tags,
  `<html:extra-raw-content>` children raising, and a letterhead `local-ref` raising — plus
  block layout and an invisible duplicate sub-report found while verifying. Fixed in the
  engine (new `native/richtext.py`; row/block layouts; `line-height`), synthetic tests for
  each construct, every v11–v20 copy synced; all 9 fixtures and 19 other client reports
  render pixel-identically; acceptance matrix re-run.

- **2026-12-02 — Java parity on a whole client (twg, 29 reports)**: each twg report was
  rendered by the native engine and by the Java server (local Tomcat) from the same `.prpt`
  and record, and compared character by character, then word by word by position
  (`pdftotext -bbox`). Fixed: core attribute-expressions, datadefinition expressions
  (formulas, TotalGroupSum, PageOfPages), parameters in the data row, `null-value`, text
  colour, zero-width characters, sibling sub-reports, inherited alignment (into
  sub-reports too), percentage y, font-size style-expressions, 12pt HTML text, sub-report
  min-height and root borders, percentage-height cells. All 29 print Java's text; 25 of 26
  renders have no word more than 2pt off (`LESSONS.md` 2026-12-02). Matrix 23/23.

- **2026-12-02 — twg on a copy of production data**: the switch rehearsed on a restored copy
  of twg's production database; 30 renders with real records against Java. Eight gaps the test
  records had not shown, each probed on the Java server: sub-reports flowing over pages (a long
  PHIC letter lost rows), the sub-report's page bands on its pages, each page header from its
  page's first row, `YYYY` week-year, table-cell padding in px, HTML line-height, all-NULL rows,
  sub-report root padding. All 30 print Java's text on the same pages; 26 within 2pt. Matrix 23/23.

## How it was built

Brainstorm → spec → plan → task-by-task execution with an independent review per
task. Reviews produced rulings (recorded in the ledger and expanded in
`DECISIONS.md`); several became repo policy (harness shims over venv mutations,
`.catch` over `guardedCatch`, the Task 12 doc sweep). The 9-agent survey of the
actual local Odoo trees — not the documentation — is why the family tables cite
file:line evidence rather than folklore.

## Where the evidence lives

- `build-log/2026-08-21-sdd-ledger.md` — the verbatim execution ledger: every task's
  dispatch, review verdict, rulings, and fix rounds.
- `build-log/reports/task-N-report.md` — each task's exact commands and outputs.
- Branch: `feat/odoo-11-19-layout`, commits `ee2e240` (gitignore) through the
  acceptance-matrix commit — `git log --oneline --reverse` reads as the build story.
