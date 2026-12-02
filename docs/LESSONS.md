# Lessons — gotchas discovered while building

Each: **symptom → cause → fix → where it lives**.

- **Odoo ≤12 crashes on image fields in a fresh DB** → Pillow ≥ 10 removed
  `Image.ANTIALIAS` and Odoo ≤12 core still references it (the local odoo12 venv has
  Pillow 11.3) → a harness-only `sitecustomize.py` restores the alias via PYTHONPATH,
  never touching the venv → `tools/pil_compat/sitecustomize.py`, wired in
  `tools/odoo_install_test.sh` for N ≤ 12.

- **Odoo ≤15 dies at boot on macOS** → `setrlimit(RLIMIT_RSS)` returns EINVAL on
  Darwin → pass `--limit-memory-hard=0` for N < 16 on Darwin →
  `tools/odoo_install_test.sh`.

- **bash script aborts with "unbound variable" on an empty array** → macOS ships
  bash 3.2, where `"${arr[@]}"` under `set -u` errors when empty → the
  `${arr[@]+"${arr[@]}"}` idiom → all `tools/*.sh`.

- **Odoo 13/14 UI never unblocks after a render error** → `guardedCatch` skips
  rejections whose reason is an `Error` instance → use `.catch` with an
  `errorMessage()` normalizer → `v13/v14 …/static/src/js/action_manager.js`.

- **"[object Object]" notifications + a second crash dialog on 11–12** → `_rpc`
  rejects with `(error, $.Event())` on 11–12 (vs `{message, event}` on 13+), and
  without `event.preventDefault()` Odoo's own crash handler also fires → per-family
  fail handlers + `preventDefault` → `v11/v12 …/action_manager.js`.

- **jQuery 1.11 Deferreds are not Promises** → they don't assimilate native
  Promises, have no `.catch`, and errors *thrown* in callbacks are simply uncaught →
  v11/v12 JS stays in Deferred idiom end to end → `v11/v12 …/action_manager.js`.

- **HttpCase JSON posts 400 on Odoo 16+** → test mode rejects requests lacking the
  test-request-key cookie → post through `self.opener`, never a bare
  `requests.Session` → every `vNN/…/tests/test_controllers.py` (16+ effective).

- **Odoo's `--logfile` appends across runs** → stale failures from a previous run
  show up in the scan → the harness truncates the logfile before each run →
  `tools/odoo_install_test.sh`.

- **py3.6 venv ends up with corrupted Pillow dylibs** → upgrading the bootstrap pip
  and installing packages in the SAME invocation corrupts wheels being unpacked →
  split `pip install --upgrade pip` from the package install →
  `tools/engine_matrix.sh`.

- **reportlab 3.5.55 fails to build on current Clang** → implicit-function-
  declaration is an error now → `CFLAGS=-Wno-error=implicit-function-declaration`
  for that one pin (odoo14 venv repair) → task 9 report, `build-log/reports/`.

- **Odoo 19 renamed things** → `res.users.groups_id` → `group_ids`; JSON route
  `type='json'` is only a deprecation alias of `'jsonrpc'` → detection in the shared
  tests; real name in v19's controller → `v19/…`, `tests/test_controllers.py`.

- **`_('msg %s', x)` raises on Odoo 11–13** → `_()` is single-argument there →
  always `_('msg %s') % x` → all model/controller code, all versions.

- **`selection_add` without `ondelete` warns/fails from Odoo 14** → required 14+,
  invalid earlier → present in v14–v19, absent in v11–v13 → `models/ir_actions_report.py`.

- **View syntax is a hard fence at 17** → `attrs=` rejected from 17; python-expression
  attributes rejected before 17 → two view files families →
  `vNN/…/views/report_views.xml`.

- **Real `.prpt` files embed client DB credentials** → Pentaho Report Designer
  writes the JDBC connection (including `encrypted:` password blobs) into
  `datasources/sql-ds.xml` → scrub before committing; a test enforces it →
  `tools/scrub_fixture.py`, `engine/native/tests/test_fixtures_scrubbed.py`.

- **Bare `pytest` at the repo root exploded** → nine synced copies mean duplicate
  test basenames, which pytest's default collection can't handle → `pytest.ini`
  pins testpaths to the canonical suite → `pytest.ini`.

- **Engine tests errored outside this machine** → fixtures lived outside the repo →
  vendored fixtures + a conftest whose `_FixturePath.read_bytes()` SKIPS when a
  fixture is absent (never FileNotFoundError) → `engine/native/tests/conftest.py`.

- **`from __future__ import annotations` hides 3.10-only syntax** → postponed
  evaluation means `X | None` in annotations imports fine on 3.7–3.9 and then the
  file fails on 3.6 anyway — and without the import the same syntax fails everywhere
  below 3.10 → the floor is enforced by *compiling* with py3.6, not by review →
  `engine/native/COMPAT.md`, `tools/test_matrix.sh` step 2.

- **Odoo 11 at-install tests silently run zero tests** → the at-install slot is
  demo-gated and the harness uses `--without-demo=all` → the `tagged` fallback sets
  `post_install`/`at_install` class attrs so the suite lands in the post-install
  slot → `v11/…/tests/__init__.py` (+ DECISIONS.md entry).

- **Odoo 11 `HttpCase.authenticate` can't see the test's users** → it reads through
  a second cursor; two open cursors are mutually invisible at READ COMMITTED → a
  real `self.cr.commit()` in the user fixture; safe only because the DB is
  throwaway; committed users outlive the test, so logins are unique per run →
  `v11/…/tests/test_controllers.py`.

## 2026-09-17 — Java-server parity (NextAsia Land)

- **Line items print on top of each other** → the details band has no height of its
  own; every cell is `min-height="100%"` + `dynamic-height="true"`, and a percentage
  height counted as 0 → a dynamic percentage-height text cell contributes its
  measured text height → `renderer._element_height`.

- **"Nothing Follows", GRAND TOTAL, "Received By" missing** → `details-footer` (and
  `details-header`) were skipped, and Report Designer writes their elements directly
  under the section tag (no `<root-level-content>`) → `bundle._section_band` +
  `Group.details_header/details_footer`.

- **Delivery Receipt shows only its header** → the whole line grid and signature block
  live in the `<watermark>` band (styles.xml), which was parsed but never painted →
  paint the watermark first on every page, taking no flow space → `_Flow._start_page`.

- **Empty report downloads as a broken PDF** → reportlab drops a page nothing was
  drawn on, producing a 0-page PDF; Java returns one blank page → `showPage()` when
  page 1 is empty → `NativeRenderer.render`.

- **Serif text where Java prints Arial; different glyphs on Odoo.sh** → text styles
  weren't inherited from the enclosing band (unset face → Serif), and Arial resolved
  to whatever TTF the host had → band→element text-style inheritance
  (`bundle._inherit_text_styles`) + base-14 Helvetica (`fonts.resolve`).

- **Quantities print `2` / `30.0` instead of `2.00`** → text-fields went through the
  number-field default format, and Odoo's cursor casts NUMERIC to float → Java
  `String.valueOf` semantics for text-fields (`formats.format_text_value`) + a
  Decimal side cursor in the glue (`_pentaho_execute_query`). Benchmarks that query
  with raw psycopg2 see Decimals and hide the Odoo half — render through Odoo too.

- **Same report, different line order on two copies of one database** → the report
  SQL has no `ORDER BY`, so rows come out in physical order, which a dump/restore
  changes → not an engine bug: add `ORDER BY` to the `.prpt` query (Odoo's `_order`
  for the line model), and bump the client module version so its report XML
  (`pentaho_load_file`) reloads the file.

- **Grep says Odoo 19 has no `cursor._cnx`** → it's annotated
  (`self._cnx: PsycoConnection = …`) → grep `self._cnx` without `=`.

- **`tools/odoo_install_test.sh`: `createdb: command not found`** → Postgres.app's
  client tools aren't on a non-login shell's PATH → prefix
  `/Applications/Postgres.app/Contents/Versions/latest/bin` before running
  `tools/test_matrix.sh`.

## 2026-11-30 — Odoo 20

- **v19 copy on Odoo 20: `Couldn't load module pentaho_reports`, 0 test lines** →
  `odoo/http.py` became the `odoo/http/` package and no longer re-exports
  `content_disposition` (`ImportError`) → `from odoo.http.stream import
  content_disposition` → `v20/…/controllers/main.py`.

- **Odoo 20: every `TestPentahoRender` test errors in `setUp`, "use BinaryValue instead
  of bytes"** → Binary fields now hold a `BinaryValue`; a write accepts a base64 `str`,
  a `BinaryValue` or `{filename, content}`, never `bytes` → write a base64 `str` (tests,
  `_read_file_from_addons`) → `v20/…/models/ir_actions_report.py`, `tests/test_render.py`.

- **Odoo 20 read side: `base64.b64decode(record.pentaho_file)` does not fail** →
  `BinaryValue` implements `__buffer__` (raw bytes), so `b64decode` happily "decodes" the
  zip itself into garbage → read `record.pentaho_file.content` →
  `_pentaho_prpt_content`. Grep the glue for `b64decode(` on field values when a
  version changes field types.

- **Migrations folder still `19.0.2.0.0` after `git mv -k … || mv …`** → the copied
  folder is untracked; `git mv -k` skips it silently and exits 0, so the `mv` fallback
  never runs → use plain `mv` for paths inside a fresh copy; check
  `git show --name-only` before committing.

- **`python -m pytest`: `python: command not found`** → no unversioned `python` on the
  Mac's PATH, and Homebrew's `python3` has no reportlab → run the engine suite with an
  Odoo venv's interpreter (the odoo20 venv has pytest, pypdf and reportlab 4.1.0).

## 2026-11-30 — a v19 client (twg) moving from the Java server to the native renderer

- **Statement of account: every detail row 0pt tall, rows stack into a black block, columns
  overlap** → the details row is a `layout="row"` band of `min-height="100%"` cells at
  arbitrary, overlapping x; the engine laid it out as a canvas, where a percentage height
  counts 0 and x is honored → row/block layouts (`renderer._flow_children`): children in
  order, x/y ignored, a percentage text cell takes its content height and then fills the row.

- **Column captions 180pt below their band** → the same row band's labels carry stray
  `y="180"` that only a canvas honors → row layout ignores child y.

- **Totals printed twice** → the last sub-report is a hidden duplicate (root style
  `visible="false"` in its `layout.xml`), and the engine ignored the root visibility →
  `NativeRenderer._subreport_emitter` skips it.

- **Certificates print `<b>Ms. …</b>`, `<font color="blue"><u>…` literally** → the fields are
  `core:rich-text-type="text/html"` and the engine had no rich text → `native/richtext.py`
  + `Painter.draw_rich/measure_rich`. A text-field *without* the attribute still prints tags
  as text (as Java does).

- **`UnsupportedFeature: element 'extra-raw-content'`** → Report Designer writes the
  html-export attribute as a child element `<html:extra-raw-content>` → skip children in the
  html attributes namespace (`bundle._is_html_attribute`).

- **`UnsupportedFeature: content resource '/Users/…/LETTERHEAD….jpg'`** → not the
  `resourcekey:` design-time suffix (those already resolved to `resources/…`), but a
  *different* element with `resource-type="local-ref"` pointing at the designer's Mac → read
  `resource-type`; a local-ref not in the bundle draws nothing, as on a Java server. Read the
  failing XML element before trusting the error text's shape.

- **Bold text looks regular in `pdftoppm` PNGs on macOS** → poppler substitutes a non-bold
  face for the non-embedded base-14 `Helvetica-Bold`; the PDF is right (`pdffonts` lists
  `Helvetica-Bold`) → judge bold with macOS's rasterizer (`sips -s format png x.pdf --out
  x.png`, page 1) or Preview.

- **COE reports cannot be rendered from the dev database** → `coe_request` is empty and the
  report SQL concatenates nullable joins → for local evidence, prepend a read-only CTE that
  shadows `coe_request` with one synthetic request for a real employee (never commit it).

- **A switched client's button raises `render_report() missing … 'report_id'`** → client
  code calls the Tomcat module's way, `report.with_context(a={...}).render_report()` →
  v17–v20 read that form (`_pentaho_legacy_call`); grep a client for `render_report(` before
  switching it, and note callers that unpack three values: they were already broken on the
  Tomcat 18/19 module, which returns four.

## 2026-12-02 — Java parity on a whole client (twg, 29 reports)

Every twg Pentaho report was rendered with the same `.prpt` and data through the local Java
server (`tomcat10/webapps/pentaho-reports-for-odoo`, XML-RPC `report.execute`) and natively,
and the text compared with whitespace removed. Before this, the local check only asked
"does it render"; five gaps showed up only beside Java.

- **BIR invoice prints "Zero Rated", "VAT", "Exempt" stacked, and amounts in every tax
  column** → the labels' text and the amounts come from `<attribute-expression
  namespace=…/core name="value"|"field" formula="=IF([tax]=[tax_name3];…)">`, which were
  skipped → evaluate core `value`/`field` expressions per row (`renderer._expression_value`).
  The value formula's result is what prints (Java prints `0.00` for the false branch).

- **A credit note's BIR invoice says "Zero-Rated Sales"** → `[tax]=[tax_name3]` with both
  NULL was true natively, false in Java → `formula._equal(None, None)` is False.

- **Payslip totals, BIR 2306 totals missing; SOA has no "Page 1 of 4"** → they are
  datadefinition `<expression>`s (TotalGroupSumFunction, a `SUM(IFNA(…))` formula,
  PageOfPagesFunction) printed by `field=` → `PrptBundle.expressions` +
  `renderer._report_rows` (formulas per row, group sums over the whole (sub)report, 0 for
  none) + `_Flow` page counter with a counting pass first.

- **SOA's statement number (a report parameter) missing** → Java's data row carries the
  report parameters beside the query columns → rows start from the parameters
  (`_report_rows`, `_empty_row`); a column wins over a parameter of the same name.

- **Receiving report prints no line items** → the line sub-report is written as a SIBLING
  after the details' `<root-level-content>`, which was the only child read →
  `bundle._with_section_subreports` (band, then the sub-reports, as a block).

- **Serial-number BIR invoice misses five `0.00`** → `core:null-value="0.00"` prints for a
  NULL field → `Element.null_value`.

- **A box before "For inquiries" on the PHIC letter** → the label starts with U+FEFF; Java
  draws nothing → `painter._drop_invisible` (zero-width characters).

- **Payslip captions ("Earnings", "Amount") invisible in their black bars** → white text:
  Report Designer writes the colour as `content-styles color="white"`; every text was painted
  black → `Style.color` (parsed from content- and text-styles, inherited like the font) used by
  `Painter.draw_text` and as the base colour of rich text.

- **Text sits ~5pt off in its box (BIR invoices, delivery receipts)** → `alignment` and
  `vertical-alignment` were read per element only; Java inherits them from the band like the
  font → `Style.INHERITED_TEXT` includes align/valign (common-styles marked explicit).

- **SAR page header 10pt low** → `y="10%"`: Java resolves a percentage y against the parent
  band's height (0 when it has none); it was read as 10 points → `bundle._resolve_percent_y`.

- **IAJW invoices' payment term 2pt too big, words drift up to 21pt** → a style-expression
  `font-size = IF(LEN([term])>15;8;10)` → formula `LEN` and `<` `>` `<=` `>=`, and
  `_row_styled` applies the `font-size` key.

- **Payslip attendance lines 6.5pt high** → the band holding the sub-report sets
  `vertical-alignment="middle"`; inheritance stopped at the sub-report → the sub-report's root
  inherits from the sub-report element (`_inherit_text_styles(parent)`).

- **Clearance/COE letter body ~8% narrower** → Java sets `rich-text-type="text/html"` text at
  12pt whatever the element's font-size (probed on the Java server with the label at 8, 11 and
  16pt: identical output) → `painter.RICH_TEXT_SIZE`.

- **PHIC letter footer 20pt high** → an empty sub-report still takes its root style's
  min-height (20) → emitter and measurer return `max(height, root min-height)`.

- **Receiving report: "Remarks:" printed over the line item, table's side and bottom rules
  missing** → the line cells are non-dynamic `min-height="100%"` in a canvas band, measured
  as 0; and the sub-report's root borders were never drawn → a percentage-height text cell
  takes its text height, dynamic or not (Java: the row is one line tall; this reverses the
  untested 2026-11-30 canvas guess), and the root style's borders frame the sub-report at the
  width it sits in (`emit_subreport(..., width)`). The local Java server prints a missing-glyph
  box for that report's "Remarks:"/"Received by:" labels — a font problem of that Tomcat, not
  a reference.

- Still different: a text that is longer than its box — Java ends it with `..` (PHIC
  letter's 14-character PEN prints `12-34567890 ..`), native wraps it to a second line.
  Left as is: the existing rule "all wrapped lines render" came from other Java evidence;
  settle it with a second Java case before changing either.


## 2026-12-02 — twg on a copy of production data (30 renders against Java)

Real data showed what the test records did not. Each finding was probed on the Java server
(the same `.prpt`, modified SQL or parameters) before the engine changed.

- **PHIC dates printed `2026-01-07` instead of `01/07/2026`** → the format is `MM/dd/YYYY`;
  `YYYY` (Java's week-year) was not in the token map, so the whole pattern fell back to ISO →
  `formats._java_week_year` (US rules: weeks start on Sunday, week 1 holds 1 January).

- **A long PHIC letter lost its rows off the bottom of the page** (58 remittances → rows drawn
  at y −469) → a band was never split: taller than the page, it was painted whole → the flow
  places a block band holding a sub-report child by child and the sub-report band by band
  (`_Flow._split`, `emit_subreport.sections`).

- **Java's continuation pages had no letterhead** → a page that starts while a sub-report
  prints takes the sub-report's own page header and footer, not the master's (58-row letter:
  letterhead on page 1 only, rows from the top margin) → `_Flow.active_sub`.

- **Loan report: the loan name missing from page 2's header** → Java evaluates each page
  header with the first row printed on that page (the column is NULL on some rows) →
  `_Flow.emit(..., page_row)`; a flowed sub-report keeps the master row.

- **COE without compensation: body lines 12pt apart instead of 23.5** → the cells are
  `style="padding: 0.08px 0"`; Java counts a CSS px in a table cell's padding as 72pt and pads
  every line of the cell (1px → 72pt above and below each line; padding on `<p>` applies once)
  → `richtext._cell_padding`, `Line.pad_top/pad_bottom`.

- **Clearance letters 4pt low** → HTML text with `line-height="20"`: Java puts the text at the
  top of each line and the extra space below; plain text (PHIC labels, line-height 15) stays
  centred → `Painter.draw_rich`.

- **Payslip without earnings: 13pt gap before "Total Earnings"** → the LEFT JOIN returns one
  row of NULLs; Java gives a plain band of all-NULL fields no height (an empty string or one
  value keeps it) → `renderer._all_null_row`, kept to the probed shape.

- **SOA closing paragraph 3.8pt high** → the sub-report root's `padding-top="3"` was ignored →
  the emitter insets the content by the root's top/bottom padding and border.

- **A PostgreSQL 18 dump does not restore into 17** (`NOT NULL id,` inside `CREATE TABLE` for
  the `ir_act_*` tables that inherit `ir_actions`) → convert with `pg_restore -f`, drop those
  constraint lines (17 inherits the parent's NOT NULL), load with `psql`.

- Still different, by a few points horizontally, one or two words each: a bold heading Java lets
  overflow its 100pt box by 1pt instead of wrapping (loan report), a name in HTML (COE), one
  right-aligned amount (stock move form), and the receiving report's labels, which the local
  Tomcat prints as missing-glyph boxes.

