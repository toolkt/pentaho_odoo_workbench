"""datadefinition.xml <expression>s (Report Designer's "functions") and
parameters read as fields.

Shapes from a v19 client's (twg) reports, rebuilt as synthetic bundles:

* payslip: each sub-report sums its lines with a TotalGroupSumFunction
  (no group property: the whole sub-report) and prints the total in its
  report footer — Java prints 25,000.00 / (3,554.10), the native engine
  printed nothing;
* BIR 2306: a formula expression ``=SUM(IFNA([a];0);IFNA([b];0))`` printed as
  a field, and a total that is 0.00 when there are no rows;
* statement of account: ``Page {0} of {1}`` from a PageOfPagesFunction in the
  page footer, and a report parameter (soa_id_no) printed by a text-field —
  Java's data row carries the report parameters next to the query columns.
"""
import io
import zipfile
from decimal import Decimal

from pypdf import PdfReader

from native.bundle import PrptBundle
from native.formula import evaluate
from native.renderer import NativeRenderer

FN = "org.pentaho.reporting.engine.classic.core.function."
FONT = '<text-styles font-face="Arial" font-size="9"/>'


def _style(y=0, h=12):
    return ('<element-style><spatial-styles x="0" y="%s" min-width="300" min-height="%s"/>%s'
            '</element-style>' % (y, h, FONT))


def _field(name, y=0, fmt=None, kind="text-field"):
    f = ' format-string="%s"' % fmt if fmt else ""
    return '<%s field="%s"%s>%s</%s>' % (kind, name, f, _style(y), kind)


def _expression(name, cls=None, formula=None, **props):
    head = '<expression name="%s"' % name
    if cls:
        head += ' class="%s%s"' % (FN, cls)
    if formula:
        head += ' formula="%s"' % formula.replace('"', "&quot;")
    if not props:
        return head + "/>"
    body = "".join('<property name="%s">%s</property>' % kv for kv in props.items())
    return head + "><properties>%s</properties></expression>" % body


def _report(details="", footer="", expressions="", page_footer="", page_h=None):
    page = ('<page-definition pageformat="LETTER" orientation="portrait" margin-top="0" '
            'margin-left="0" margin-bottom="0" margin-right="0"/>')
    styles = "<r>%s<page-footer>%s</page-footer></r>" % (page, page_footer)
    parts = {
        "styles.xml": styles,
        "datadefinition.xml": '<r><data-source report-query="Q"/>%s</r>' % expressions,
        "datasources/ds.xml": (
            "<sql-datasource><query-definitions><query name=\"Q\"><static-query>"
            "SELECT * FROM t</static-query></query></query-definitions></sql-datasource>"),
        "layout.xml": (
            "<r><report-footer><root-level-content>%s</root-level-content></report-footer>"
            "<group><data-body><details><root-level-content>%s</root-level-content></details>"
            "</data-body></group></r>" % (footer, details)),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _pages(prpt, rows, parameters=None):
    out = NativeRenderer(lambda sql, params: [dict(r) for r in rows]).render(
        prpt, dict({"ids": [1]}, **(parameters or {})))
    return [p.extract_text() for p in PdfReader(io.BytesIO(out)).pages]


def _text(prpt, rows, parameters=None):
    return "\n".join(_pages(prpt, rows, parameters))


LINES = [{"line": "Basic", "amount": Decimal("20000.00")},
         {"line": "Allowance", "amount": Decimal("5000.00")},
         {"line": "Blank", "amount": None}]
SUM = _expression("amount_sum", "TotalGroupSumFunction", field="amount")


def test_expressions_are_parsed():
    prpt = _report(_field("line"), expressions=SUM + _expression("f", formula='=IF([a]=1;"x";"y")'))
    exprs = PrptBundle.from_bytes(prpt).expressions
    assert [(e.name, e.kind, e.formula, e.properties) for e in exprs] == [
        ("amount_sum", FN + "TotalGroupSumFunction", None, {"field": "amount"}),
        ("f", None, '=IF([a]=1;"x";"y")', {}),
    ]


def test_total_group_sum_prints_in_report_footer():
    prpt = _report(_field("line"), footer=_field("amount_sum", fmt="#,##0.00", kind="number-field"),
                   expressions=SUM)
    assert "25,000.00" in _text(prpt, LINES)


def test_total_group_sum_is_known_on_every_row():
    # a Total* function is computed over the whole group before printing
    prpt = _report(_field("amount_sum", fmt="#,##0.00", kind="number-field"), expressions=SUM)
    assert _text(prpt, LINES[:2]).count("25,000.00") == 2


def test_total_group_sum_of_no_rows_is_zero():
    prpt = _report(_field("line"), footer=_field("amount_sum", fmt="#,##0.00", kind="number-field"),
                   expressions=SUM)
    assert "0.00" in _text(prpt, [])


def test_formula_expression_with_sum_and_ifna():
    prpt = _report(_field("base_t", fmt="#,##0.00", kind="number-field"),
                   expressions=_expression("base_t", formula="=SUM(IFNA([m1];0);IFNA([m2];0))"))
    text = _text(prpt, [{"m1": Decimal("10.50"), "m2": None}, {"m1": None, "m2": None}])
    assert "10.50" in text and "0.00" in text


def test_formula_functions():
    assert evaluate("=SUM(1;2;[a])", {"a": Decimal("0.5")}) == Decimal("3.5")
    assert evaluate("=SUM([a];[b])", {"a": None, "b": None}) == 0
    assert evaluate("=IFNA([a];7)", {"a": None}) == 7
    assert evaluate("=IFNA([a];7)", {"a": 3}) == 3


def test_parameter_prints_as_a_field():
    prpt = _report(_field("line") + _field("soa_id_no", y=14))
    assert "SOA-0042" in _text(prpt, LINES[:1], {"soa_id_no": "SOA-0042"})


def test_query_column_wins_over_parameter_of_same_name():
    prpt = _report(_field("line"))
    assert "Basic" in _text(prpt, LINES[:1], {"line": "from-parameter"})


def test_page_of_pages_in_page_footer():
    expressions = _expression("page_no", "PageOfPagesFunction", format="Page {0} of {1}")
    prpt = _report(_field("line", fmt=None) + "", expressions=expressions,
                   page_footer=_field("page_no"))
    # 792pt pages, 12pt rows: 150 rows run onto three pages
    rows = [{"line": "row %d" % i} for i in range(150)]
    pages = _pages(prpt, rows)
    assert len(pages) >= 2
    for i, text in enumerate(pages, 1):
        assert "Page %d of %d" % (i, len(pages)) in text


def test_unknown_function_class_is_ignored():
    prpt = _report(_field("line"), expressions=_expression("x", "ItemCountFunction"))
    assert "Basic" in _text(prpt, LINES[:1])
