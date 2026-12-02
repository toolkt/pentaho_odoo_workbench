# Decision log

Format: **Decision** — Date — Context — Alternatives — Why — Cost if wrong.
Rulings made mid-build (from the SDD ledger, `build-log/2026-08-21-sdd-ledger.md`)
are entries like any other.

---

**Per-version FOLDERS, not Odoo.sh branches** — 2026-08-21 — nine Odoo versions must
be shippable from one repo — *Alternatives:* one branch per Odoo version (the
Odoo.sh convention) — *Why:* Odoo.sh only auto-loads modules at a repository's root;
clients copy `vNN/pentaho_reports` into their own repo anyway, and folders keep one
history, one CI, one diffable tree — *Cost if wrong:* a re-layout; no code changes.

**One canonical engine with nine REAL copies** — 2026-08-21 — the renderer must be
identical everywhere — *Alternatives:* symlinks; a pip package; per-version forks —
*Why:* Odoo module folders must be self-contained when copied out (symlinks break,
pip is unavailable on Odoo.sh); forks would drift instantly. Byte-identical copies +
`tools/sync_native.py` + `tools/check_drift.py` (and a pytest) give self-containment
AND drift protection — *Cost if wrong:* sync friction only.

**Python floor 3.6, not 3.5, not 3.7+** — 2026-08-21 — Odoo 11's local venv runs
3.6.8; the engine used 3.7 features (`dataclasses`, postponed annotations) —
*Alternatives:* 3.5 (the `odoo:11` Docker image); keep 3.7 and drop v11 — *Why:* the
actual deployment target is the 3.6.8 venv; 3.5 would forbid f-strings for marginal
benefit. Port = plain `_Record` classes + `typing.Optional/List/Dict` — *Cost if
wrong:* an informed exclusion documented in `engine/native/COMPAT.md`.

**Throwaway DBs `pentaho_test_vNN` as acceptance** — 2026-08-21 — proving "installs
on Odoo NN" needs a real install — *Alternatives:* mock-level tests only — *Why:*
the failure modes that matter (asset bundles, route types, ORM decorators) only
surface in a real `odoo-bin -i … --test-enable`; DBs are created `createdb -O odooNN`
and always dropped — *Cost if wrong:* slower acceptance runs.

**`engine/native/` keeps the import name `native`** — 2026-08-21 — the module
imports `from .native…`/`native.*` — *Why:* the synced copy sits at
`vNN/pentaho_reports/native/`, so keeping the package name makes canonical and copy
import-identical; tests run unchanged in both places — *Cost if wrong:* renames.

**Vendored, credential-scrubbed fixtures** — 2026-08-21 — the committed engine tests
referenced `.prpt` files OUTSIDE the repo (26/91 errored), and the real files embed
client JDBC credentials — *Why:* tests must be self-contained; `tools/scrub_fixture.py`
rewrites user→`demo`, password→empty, url→`jdbc:postgresql://localhost/demo`, and
`test_fixtures_scrubbed.py` enforces it forever. The renderer never reads the JDBC
block, so scrubbing changes nothing functionally — *Cost if wrong:* none.

**Synthetic `partner_list.prpt` instead of Piaggio-bound module tests** — 2026-08-21
— the old Odoo-side tests needed a specific client DB — *Why:* a fixture whose query
targets `res_partner` runs on any fresh Odoo DB, so one version-agnostic test suite
serves all nine folders — *Cost if wrong:* one derived fixture to maintain.

**Version-agnostic module tests** — 2026-08-21 — nine copies of tests would drift —
*Why:* single test design with capability detection: `tagged` fallback (11),
`group_ids`/`groups_id` (19), JSON via `self.opener` (16+ test mode), dispatch-shape
detection — the same files pass 11→19 — *Cost if wrong:* slightly denser tests.

**JS resolves reports by `report_name`** — 2026-08-21 — the action payload differs
across versions — *Why:* `report_name` is present and stable in the action on every
version; ids are not — *Cost if wrong:* an extra RPC.

**Per-version dispatch aliases over one shared name** — 2026-08-21 — Odoo's generic
report machinery calls `render_<type>` (11–13), `_render_<type>(res_ids)` (14–15),
`_render_<type>(report_ref, res_ids)` (16+) — *Why:* meet each version's contract
exactly and funnel into the shared `_render_pentaho_report` — *Cost if wrong:* the
dispatch test fails loudly.

**Keep the `fileToken` cookie contract** — 2026-08-21 — legacy `session.get_file`
(the v11 path) polls a `fileToken` cookie to unblock the UI — *Why:* without it the
UI blocks forever on v11; harmless elsewhere — *Cost if wrong:* stuck spinners.

**v19 route `type='jsonrpc'`** — 2026-08-21 — Odoo 19 renamed the JSON route type,
keeping `'json'` only as a deprecation alias — *Why:* write the real name where it
exists; 17–18 keep `'json'` — *Cost if wrong:* deprecation warnings.

**Harness shims instead of venv mutations** — 2026-08-21/23 — several local venvs
fight the harness — *Decisions:* `--limit-memory-hard=0` on Darwin for N<16 (Odoo
≤15 calls `setrlimit(RLIMIT_RSS)`, EINVAL on macOS); `tools/pil_compat/
sitecustomize.py` via PYTHONPATH for N≤12 (Pillow ≥10 removed `Image.ANTIALIAS`,
Odoo ≤12 core needs it); `pytest.ini` testpaths (duplicate test basenames across
synced copies break bare pytest) — *Why:* the user's venvs are production tooling;
the harness adapts, not the environment — *Cost if wrong:* harness-only quirks.
**The single sanctioned venv change:** `odoo14/venv` gets `reportlab==3.5.55` — that
venv shipped broken (no reportlab at all), so this is a repair, not a preference.

**`.catch` instead of `guardedCatch` on 13–14** — 2026-08-21 (Task 9 review ruling)
— `guardedCatch` skips rejections whose reason is an `Error` instance, so a thrown
error never unblocked the UI — *Why:* `.catch` + an `errorMessage()` helper handles
every shape — *Cost if wrong:* none (the file is the family reference).

**`errorMessage()` + `event.preventDefault()` on 11–12** — 2026-08-21 (Task 9/10
rulings) — `_rpc` rejects with `(error, $.Event())` on 11–12 and `{message, event}`
on 13+; without `preventDefault` Odoo also shows its own crash dialog on top of our
notification, and jQuery 1.11 Deferreds neither assimilate native Promises nor catch
thrown errors — *Cost if wrong:* double dialogs, "[object Object]" toasts.

**Two v11-only test shims** — 2026-08-21 (Task 11 review ruling, verified against
Odoo 11 source) — (a) the `tagged` fallback sets `post_install`/`at_install` class
attrs because Odoo 11's at-install slot is demo-gated and the harness runs
`--without-demo=all`; (b) a real `self.cr.commit()` in the user fixture because
Odoo 11's `HttpCase.authenticate` reads through a second cursor that cannot see
uncommitted rows — *Why:* both are contracts of Odoo 11 itself; the DB is
disposable — *Cost if wrong:* v11 test isolation only (users leak per run; logins
are unique per run).

**Doc sweep routed to Task 12** — 2026-08-21 (Task 10 review ruling) — the manifest/
index.html Python-API example named `_render_pentaho(report.id, ids, {...})` — wrong
name on 11–13 and wrong arity everywhere — *Why:* fix once across all nine folders by
pointing the example at `render_report(report.id, ids, data)` (same contract on every
version) — *Cost if wrong:* a doc example only. Done in Task 12 (2026-08-23).

**Task 13 added; Task 12 commits without pushing** — 2026-08-21 (user request) —
the repo must be self-documenting (this file is part of that), and branch
integration happens once at the end via the finishing-a-development-branch flow —
*Cost if wrong:* documentation debt only.

---

## 2026-09-17 — Java-server parity (NextAsia Land benchmark)

Evidence: `build-log/reports/2026-09-17-nextasia-java-parity.md`.

**The Java server's real output is the fidelity reference** — 2026-09-17 — NextAsia
Land compared every report printed by `tk_pentaho_v18` (Tomcat Java server) with the
native engine on Odoo.sh — *Alternatives:* keep calibrating against a Report Designer
render on a workstation — *Why:* that's what clients compare against; 17 reports ×
22 records were rendered by both engines from the same database and diffed (pages,
text, ink overlap) — *Cost if wrong:* nothing irreversible; the calibration tests
keep their Java-measured geometry.

**Arial → base-14 Helvetica (no TTF embedding)** — 2026-09-17 — the Java server on
Linux has no Arial and writes non-embedded Helvetica; the engine embedded whatever
TTF the host had (Liberation Sans on Odoo.sh, Arial on macOS), so glyphs and widths
changed per host — *Alternatives:* bundle a TTF in the module — *Why:* Helvetica is
what the reference prints, every PDF viewer has it, and the output is identical on
every host; Arial and Helvetica share advance widths, so the Java wrap-count
calibration still passes (that test is no longer skipped) — *Cost if wrong:* a
client whose Java server had real Arial sees Helvetica glyphs (same metrics).

**Sub-report `<parameter-mapping>` input parameters** — 2026-09-17 — the engine ran
every sub-report with the master's top-level parameters (AP Voucher `KeyError: 'id'`;
multi-record PRS printed all records' lines) — *Why:* `name → alias` copies the master
row field (else master parameter) per master row; `name="*"` imports all; an unknown
source arrives as NULL, as in Java; the master's reserved parameters stay visible so
bundles without a mapping behave as before; the rows cache is keyed by bundle +
bound parameters — *Cost if wrong:* a mapped sub-report query sees different values.

**An unplaced sub-report is placed by its root style x AND y** — 2026-09-17 — the
engine only took the root x ("Java ignores root y") — *Why:* that holds when the
`<sub-report>` element has its own `spatial-styles`; without them Java uses the
sub-report's root layout x and y (PRS signature sub-report `y=12`) — *Cost if
wrong:* a sub-report shifted by its root y.

**A formula subset, not a formula engine** — 2026-09-17 — style expressions were
ignored; the reports use only `IF(ISBLANK([f]); …)` and `IF([f]=""; …)` for
`visible`/`border-*-style` — *Alternatives:* a full LibreFormula implementation —
*Why:* a ~120-line evaluator covers the real usage; `ISBLANK` is NULL-only as in
Pentaho (`''` is not blank); unsupported formulas raise `FormulaError` and the static
style stands — *Cost if wrong:* a report relying on another function keeps its static
style, as before.

**`details-header`/`details-footer` emitted only when they have elements** —
2026-09-17 — these bands were skipped entirely ("Nothing Follows", grand totals) —
*Why:* emitting empty bands would change the recorded band sequence of every existing
report (and the nested-group emission tests); non-empty ones print once per leaf
partition around its rows, and around a sub-report's rows — *Cost if wrong:* none
observed.

**NUMERIC stays `Decimal` in report queries** — 2026-09-17 — Odoo registers a
global NUMERIC→float cast (`sql_db.undecimalize`), so a `numeric(…,2)` text-field
printed `30.0` where Java (BigDecimal) prints `30.00` — *Alternatives:* registering
the Decimal cast on Odoo's own cursor (leaks Decimals into the ORM for the rest of
the request); a new registry cursor (loses the request's transaction) — *Why:* a side
psycopg2 cursor of the same connection shares the transaction and snapshot, and a
cursor-scoped `register_type` affects nothing else; `TestCursor` (12+) is unwrapped
via `_cursor`, and without a connection the plain cursor path is kept — *Cost if
wrong:* floats again (the previous behavior), never a crash.

## 2026-11-30 — Odoo 20 (`v20/pentaho_reports`)

Evidence: `build-log/reports/2026-11-30-odoo-20.md`; survey: the "Odoo 20" section of
`superpowers/specs/2026-08-21-odoo-version-api-survey.md`.

**v20 is family C, copied from v19, changed only where the survey demands** —
2026-11-30 — Odoo 20 keeps the report-handler registry, python-expression views,
`jsonrpc` routes and the `_render_<type>(report_ref, res_ids, data)` dispatch — *Why:*
the v19 → v20 diff is then exactly the two Odoo 20 API changes (the
`content_disposition` import and Binary values) plus the mechanical edits — *Cost if
wrong:* a v20-only behavior hiding in the copy; the install test and survey bound it.

**v19 stays the family-C reference for glue changes** — 2026-11-30 — v20 is the
newer sibling — *Why:* every 17–19 behavior is defined in v19, and v20 differs from
it only by the two documented API deltas; replaying a v19 change into v20 means
applying it plus those deltas — *Cost if wrong:* a replay that copies v19's
`odoo.http` import or Binary handling into v20 fails the v20 install test at once.

**Binary writes use a base64 `str`, not a `BinaryBytes`** — 2026-11-30 — Odoo 20
rejects `bytes` on a Binary write — *Alternatives:* write
`odoo.tools.binary.BinaryBytes(raw)` — *Why:* `_read_file_from_addons` keeps its
"base64-encoded" contract with a one-token change (`.decode()`), and a base64 `str` is
accepted by every Odoo 11–20; reads use `.content` because `BinaryValue` is what a
record returns — *Cost if wrong:* none functional; a base64 round trip on load.

**The new path-load test lives only in v20** — 2026-11-30 —
`test_load_file_from_addons_path` covers the write that Odoo 20 broke and no test
exercised — *Why:* the brief for this change was not to touch v11–v19 glue; the test
is version-agnostic (base64 `str`, `_pentaho_prpt_content`) and can be replayed to the
siblings as-is — *Cost if wrong:* a sibling regression in path loading stays untested.

**No override for `/web/action/load` reading the `.prpt`** — 2026-11-30 — Odoo 20
dropped `bin_size=True` for report actions, so loading a Pentaho report action reads
the full Binary before `clean_action` strips it — *Why:* correctness is unaffected,
`.prpt` files are small, and the Print-menu bindings (`get_bindings`) do not read it —
*Cost if wrong:* a little extra I/O per report-action load.

**No new harness flag for 20** — 2026-11-30 — `odoo_install_test.sh` derives port
`18020` from `180NN` and 20 takes the 16+ branch (`--gevent-port`; Darwin-safe
`set_limit_memory_hard`, Linux-only in `odoo/service/server.py:72-73`) — *Why:* the
survey found no new CLI requirement; `engine_matrix.sh` already has 20's (Python 3.12,
reportlab 4.1.0) pair — *Cost if wrong:* none (the run passes).

## 2026-11-30 — engine gaps found switching a v19 client (twg) to the native renderer

Evidence: `build-log/reports/2026-11-30-twg-engine-gaps.md`. No Java server was available
for this client; the semantics below follow Pentaho Reporting Classic as documented and as
the reports' own design implies (fields laid on the grid the layout produces), and each is
pinned by synthetic tests.

**Row and block layouts place children in order and ignore their x/y** — 2026-11-30 — the
statement of account's details row is a `layout="row"` band of `min-height="100%"` cells at
overlapping x; the certificates use `layout="block"` bands for paragraphs and table rows —
*Alternatives:* honor x/y inside row/block bands (the old behavior for row y) — *Why:* that
is what these layouts mean in Pentaho; row: left to right by min-width, row height = tallest
child; block: top to bottom, each child at the band's width (its min-width when wider),
invisible children take no space — *Cost if wrong:* a row/block band whose designer relied
on x/y offsets renders shifted; canvas and inline bands are untouched (same code path,
pixel-identical on all 9 fixtures and 19 other client reports).

**A percentage-height text child of a row/block band takes its content height** —
2026-11-30 — `100%` cannot resolve against a band whose height is itself the result of the
layout — *Alternatives:* count it as 0 (old: rows 0pt tall, a black block of borders);
require `dynamic-height` as the canvas rule does — *Why:* CSS treats such a percentage as
auto; the cells then fill the row height, so borders line up — *Cost if wrong:* a row is
taller than Java's by the cell insets. The canvas rule (only `dynamic-height` cells grow a
band) is unchanged.

**A root-level band honors `layout="row"|"block"` too** — 2026-11-30 — a payslip report
sets `layout="block"` on its report-header root band — *Why:* same semantics as a nested
band; without it the payslip's boxes overlapped at their design-time y — *Cost if wrong:*
root bands of other reports with those layouts change; none in the fixtures.

**A sub-report whose root style is `visible="false"` prints nothing** — 2026-11-30 — the
statement of account keeps a hidden duplicate of its totals as a sub-report — *Why:* in Java
the sub-report's root style is the sub-report element's own style — *Cost if wrong:* none
seen; a visible root style behaves as before.

**Rich text: a small HTML subset, not an HTML/CSS engine** — 2026-11-30 — certificates put
`<b>`, `<font color size>`, `<u>`, `<p>`, `<br>`, one-column `<table>` rows and entities into
`rich-text-type="text/html"` fields — *Alternatives:* strip tags to plain text; a full
HTML renderer (no such dependency fits the 3.6 floor and reportlab-only rule) — *Why:* the
stdlib `HTMLParser` plus ~250 lines (`native/richtext.py`) covers every construct in the
client's SQL: styled runs, block/line breaks, HTML whitespace collapsing, Swing's
`<font size>` map (8/10/12/14/18/24/36pt), `<a href>` blue+underlined; unknown tags are
dropped with their text kept, `<style>`/`<script>` content dropped, raw tags never print;
plain text wraps exactly like a plain element — *Cost if wrong:* paragraphs get no margin
(Swing's default stylesheet gives `<p>` a top margin; the reports themselves add `<br>`
between paragraphs, which suggests Java showed none), multi-column tables flow inline,
`justify` renders left.

**`line-height` is a minimum line pitch with the leading split evenly** — 2026-11-30 — the
clearance certificates set `line-height="20"` on 11pt text, a PhilHealth letter
`line-height="15"` on 12pt — *Why:* the PhilHealth letter's overlaid fields land exactly on
its blanks with 15pt lines and half the leading above the glyphs; unset or smaller than the
font size changes nothing (calibration geometry intact) — *Cost if wrong:* lines sit up to
half a leading higher or lower than Java's.

**html-namespace attributes are ignored for PDF; other unknown elements still raise** —
2026-11-30 — `<html:extra-raw-content>` children failed the certificate with
`UnsupportedFeature` — *Alternatives:* skip every non-core namespace — *Why:* only the html
namespace is HTML-export-only by definition; an `attribute-expression` targeting it was
already skipped as an `*-expression` — *Cost if wrong:* a future output-specific namespace
raises until added.

**Resource keys parsed as CSV; a missing `local-ref` draws nothing** — 2026-11-30 — a
clearance certificate's letterhead is `resource-type="local-ref"` to a designer's
`/Users/…` file that is not in the bundle — *Alternatives:* read the path from the host;
fail the report (old) — *Why:* Java loads a local-ref from the report server's disk, where
that path does not exist, so it prints no letterhead; reading arbitrary host paths named by
an uploaded report would be unsafe. A relative local-ref naming a bundle entry is read.
`resourcekey:` values are split as Pentaho serializes them (CSV, `;`, `"` quotes) so the
triple-quoted design-time metadata never shifts the path — *Cost if wrong:* a report whose
Java server really had that file prints it there and not here (logged as a warning).

**`render_report()` accepts the Tomcat module's call (v17–v20)** — 2026-12-01 — a v19
client prints certificates with `report.with_context(a={'report_name', 'context':
{'active_ids'}, 'datas'}).render_report()`, the calling style of the Tomcat-era
`pentaho_reports` 18.0/19.0.1.x it is switching from; the native signature required a
report id, so the Print button would raise — *Alternatives:* change each client's code;
accept every Tomcat positional form too (`(ids)`, `(ids, data)`) — *Why:* the native module
is sold as a drop-in for that module, and these callers exist in several clients. Only the
no-report-id form is read the Tomcat way (`_pentaho_legacy_call`): `a` names the report, ids
and data, else the record the method is called on is the report; the return value is the
same 4-tuple both modules give. The positional forms stay native because `(ids, data)`
cannot be told apart from the web client's `(report_id, res_ids, data)` — *Cost if wrong:*
a client calling `render_report(ids, data)` the Tomcat way still needs a code change.
v11–v16 have no Tomcat `pentaho_reports` predecessor (their clients ran willowit's module).

**Evaluate core attribute-expressions, datadefinition expressions and parameters as fields**
— 2026-12-02 — twg (v19) printed wrong or missing values on BIR invoices, payslips, BIR
2306, the SOA and the receiving report beside the Java server — *Alternatives:* a general
OpenFormula engine; rewrite the client's reports without expressions — *Why:* the reports
are the client's legal forms and are fixed; the forms they use are few. Supported: core
`value`/`field` attribute-expressions (value wins; a field formula counts only when it names
a column), formula `<expression>`s per row, `TotalGroupSumFunction` without a `group`
property (whole (sub)report; 0 for no rows), `PageFunction`/`PageOfPagesFunction` (two
layout passes when page-of-pages is present), report parameters in the data row, `SUM` and
`IFNA`, `NULL = NULL` false; text colour (`color`, inherited from the band) and
`null-value` — *Cost if wrong:* a function with a `group` property, or a
formula outside the subset, still prints nothing or the static value (no error), so a report
using one must be compared with Java before a client switches.

**Layout rules taken from the Java server on twg's 29 reports** — 2026-12-02 — each pinned
by a synthetic test and measured word by word against Java PDFs (`pdftotext -bbox`):
alignment and vertical-alignment inherit like the font, also into sub-reports; a percentage
`y` resolves against the parent band's height; HTML rich text is set at 12pt; an empty
sub-report keeps its root min-height; the sub-report root's borders frame it at the width of
its place; a percentage-height text cell in a canvas band takes its text height, dynamic or
not — *Alternatives:* keep the 2026-11-30 canvas rule (only dynamic cells grow a band), which
was a reading of the documentation, not of Java output — *Why:* the Java output is the
reference (rule in CLAUDE.md); with these, 25 of 26 twg renders have no word more than 2pt
from Java — *Cost if wrong:* a canvas band of non-dynamic `100%` cells is one text line taller
than before; all fixtures and earlier client reports still pass the suite.

**Pagination and HTML rules taken from the Java server on twg's production data** —
2026-12-02 — each probed on the Java server with the twg `.prpt` and modified SQL: a block
band holding a sub-report flows band by band over pages; a page that starts inside a
sub-report takes its page bands; each page header sees its page's first row; `YYYY` is the
US week-year; a CSS px in a table cell's padding counts 72pt on every line; HTML line-height
space goes below the text; a plain band of all-NULL fields takes no space; a sub-report root's
padding insets its content — *Alternatives:* leave the rows that overflow the page painted
whole (loses data on long letters) — *Why:* the Java output is the reference, and real
production data printed these differently — *Cost if wrong:* the all-NULL rule and the px rule
are kept to the probed shapes (plain field bands; td padding in px) so other reports keep the
old behaviour.

