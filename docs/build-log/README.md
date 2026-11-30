# Build log

The preserved evidence of how this repo was built (2026-08-21 → 2026-08-23,
subagent-driven development: one implementer + one independent reviewer per task).

- `2026-08-21-sdd-ledger.md` — the verbatim execution ledger: every task's dispatch,
  review verdict, mid-build rulings (each expanded into `../DECISIONS.md`), and fix
  rounds with the commits they produced.
- `reports/task-N-report.md` — each task's report with the exact commands and
  outputs that proved its steps (N = 1…13; task 12 includes the final 21/21
  acceptance-matrix table).

The plan these tasks execute is `../superpowers/plans/2026-08-21-per-version-layout.md`;
the design is `../superpowers/specs/2026-08-21-per-version-layout-design.md`; the
per-version Odoo API facts (file:line evidence) are
`../superpowers/specs/2026-08-21-odoo-version-api-survey.md`.

- `reports/2026-09-17-nextasia-java-parity.md` — the Java-server parity fixes found in
  the NextAsia Land production benchmark, handed back to the engine and all nine
  folders, with the corpus sweep and the 21/21 acceptance matrix.

- `reports/2026-11-30-odoo-20.md` — adding Odoo 20: the survey-predicted failures on the
  plain v19 copy, the two v20 fixes, and the 23/23 acceptance matrix.

- `reports/2026-11-30-twg-engine-gaps.md` — four engine gaps found switching a v19 client
  (twg) from the Java server (row/block layouts, HTML rich text, html-export attributes,
  resource keys / local-ref), with before/after evidence and the acceptance matrix.
