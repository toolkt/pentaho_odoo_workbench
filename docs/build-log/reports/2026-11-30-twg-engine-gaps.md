# 2026-11-30 — engine gaps from a v19 client (twg)

Branch `feat/twg-engine-gaps` (from `main` 3517cdb), worked in the main checkout. Trigger:
switching a v19 client (twg) from the Java/Tomcat Pentaho server to the native renderer.
Decisions: `../../DECISIONS.md` (2026-11-30 engine-gaps section). Lessons: `../../LESSONS.md`.

The client's `.prpt` files, images, SQL and data stayed outside the repo: they were rendered
locally (read-only, against a local copy of the client's database) for before/after
evidence only. Every construct is reproduced by a synthetic test bundle built in the tests.

## Environment

- Engine suite: `odoo20/venv` (Python 3.12.12, reportlab 4.1.0, pypdf, pytest).
- Local evidence: the same venv + psycopg2 against the local dev database (Postgres.app on
  PATH), `pdftoppm -r 80` for page PNGs, macOS `sips` for page-1 PNGs (poppler draws
  non-embedded `Helvetica-Bold` with a regular face on this Mac; the PDFs do use
  `Helvetica-Bold`, per `pdffonts`).
- The certificate reports read `coe_request`, which is empty in the dev database: a
  read-only CTE prepended to their SQL shadowed it (and `coe_request_config`) with one
  synthetic request for an existing employee. `company_code` (empty in the dev database)
  was forced per render to exercise the letterhead visibility formulas.
- `LOGDIR` and `SCRATCH_VENVS` pointed at the session scratchpad (existing venvs reused).

## The gaps

| # | Report construct | Before | Cause | Fix (commit) | Test |
|---|---|---|---|---|---|
| 1 | SOA details: `<band layout="row">` without height, cells `min-height="100%"` at overlapping x; caption row with stray `y="180"` | 184 rows of 0pt stacked into a black block; captions scattered | row band laid out as a canvas: % height = 0, x/y honored | row + block layouts (`27ef22f`) | `test_row_block_layout.py` (8) |
| 2 | certificates: `core:rich-text-type="text/html"` fields/labels (`<b>`, `<font color><u>`, `<p>…</p><br><p>`, `<table><tr><td><br>`), `line-height="20"` | raw tags printed | no rich text; `line-height` ignored | `native/richtext.py`, `Painter.draw_rich`, `line-height` (`502a3c8`) | `test_rich_text.py` (15) |
| 3 | COE: `<html:extra-raw-content>` children + `attribute-expression` on the html namespace | `UnsupportedFeature: element 'extra-raw-content'` | html-export attribute parsed as an element | skip html-namespace children (`ad3cad7`) | `test_html_attributes_and_resources.py` (2) |
| 4 | clearance letterhead: `resource-type="local-ref"` → `/Users/…/LETTERHEAD….jpg` (not in the bundle); other letterheads `resourcekey:…;resources/image.jpeg;"""l:designtime::original_value=/Users/…"""` | `UnsupportedFeature: content resource '/Users/…'` | any non-`resourcekey:` value raised | CSV resource-key parse; missing local-ref draws nothing (`09245cd`) | `test_html_attributes_and_resources.py` (5) |
| + | SOA: last sub-report root style `visible="false"` (hidden duplicate totals) | totals printed twice | sub-report root visibility ignored | skip it (`eda2b4d`) | `test_subreport_with_invisible_root_style_prints_nothing` |

Gap 4 note: the error text named the design-time path, but the `resourcekey:` values with a
design-time suffix already resolved; the failing element was a separate `local-ref`. The
key parse was still made exact (CSV, so `;` inside the metadata cannot shift the path).

Block layout (`layout="block"`) appears in the same certificates (paragraph band, the
compensation table's rows) and on a payslip's root band: implemented with row. `inline`
is unchanged. No twg file uses `layout="inline"`.

## Before / after (local renders, not committed)

- SOA (partner with 184 posted invoices, as_of_date 2026-11-30): before 2 pages, rows a
  black block, captions at y+180; after 4 pages, 12.5pt rows (8pt text + 2+2 padding +
  0.5 border) with aligned column borders, captions on one line above them, totals once.
- Separated/cleared certificate: before tags printed and the block band's fields overlapping
  at their design-time y; after paragraphs stacked in order, bold names, blue underlined
  email, 20pt line pitch.
- COE without compensation: before `UnsupportedFeature`; after the four table-row
  paragraphs with empty lines between them, bold runs, the email link styled.
- COE with compensation: before tags printed and the block compensation table's rows on top
  of each other; after `<p>…</p><br><p>` as two paragraphs, table rows stacked, a hidden
  (zero) row taking no space.
- Ongoing-clearance certificate: before `UnsupportedFeature` for every company; after it
  renders; with the `local-ref` letterhead's company it prints without that letterhead (a
  warning is logged), with a `resourcekey:` letterhead's company the bundled image prints.
- Other row-layout reports of the client (stock move form, two delivery receipts): rows
  no longer overlap / sit at the correct pitch.
- Regression sweep, old vs new engine, page images at 60 dpi: all 9 repo fixtures and 19
  other client reports **pixel-identical**. Expected differences only: a payslip
  (root-level `layout="block"`: its boxes now stack instead of overlapping) and four
  PhilHealth letters (`line-height="15"` on a 12pt label: the letter's lines now sit on the
  grid its overlaid fields were designed for).

## Proof (final code)

```
$ /Volumes/Workspace/Development/OdooWorkbench/odoo20/venv/bin/python -m pytest -q
177 passed, 1 warning                     (146 on main + 31 new)
$ python3 tools/sync_native.py && python3 tools/check_drift.py
OK: all native copies identical to engine/native
$ PATH=/Applications/Postgres.app/Contents/Versions/latest/bin:$PATH \
  LOGDIR=<scratchpad>/odoo-logs SCRATCH_VENVS=<scratchpad>/venvs tools/test_matrix.sh
  drift                            PASS
  compile engine@py3.6             PASS
  compile v11 … compile v20        PASS (10 rows)
  engine matrix                    PASS (py36-rl3559, py39-rl3559, py39-rl4410, py39-rl500,
                                         py310-rl368, py312-rl410: 177 passed each)
  odoo v11 … v20 install+tests     PASS (10 rows; v20: 0 failed, 0 error(s) of 19 tests)
exit=0                             23/23 rows PASS
```

Each new test was also run against the pre-change engine: the row/block tests fail there
(7 of 8; the canvas regression guard passes on both), the gap 3/4 tests cannot even import
the new resource-key helper, and the twg bundles raise or print tags as listed above.

## Not matched / open

- No Java render of these reports was available, so geometry was checked against the
  layouts' own intent (columns lining up, fields landing on the PhilHealth letter's blanks),
  not against Java pixels. Unverified details: paragraph margins (none here), the half-
  leading placement for `line-height`, and the content height a `100%` row cell gets (text
  + insets).
- Rich text subset only: no multi-column HTML tables (cells flow inline), no `justify`, no
  lists' bullets, no images in HTML.
- Text color from `text-styles` is still not honored (the payslip's black header bars are
  meant to carry white text); found here, not changed.
- The statement of account's date columns are empty because its SQL does not select
  `date_invoice`/`date_due` on Odoo 19 — a report issue, not the engine.
