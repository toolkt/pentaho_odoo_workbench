"""Each page's header sees the first row printed on that page (Java).

twg's loan monitoring report prints the parameter-named loan in its page
header from a `loan_name` column that is NULL on rows without a deduction.
Java printed the name on page 2 (whose first row has it) and not on page 1;
native printed every page's header from the report's first row.
"""
import io

from test_subreport_params_and_row_height import (
    _letter_with_long_table, _make_prpt, _sql_datasource_part, _text_field, _text_positions,
)
from native.renderer import NativeRenderer


def _report():
    return _make_prpt({
        "styles.xml": ('<r><page-definition pageformat="LETTER" orientation="portrait" '
                       'margin-top="72" margin-left="72" margin-bottom="72" margin-right="72"/>'
                       "<page-header>%s</page-header></r>" % _text_field("loan_name", height="20")),
        "datadefinition.xml": '<r><data-source report-query="Q"/></r>',
        "datasources/ds.xml": _sql_datasource_part("Q", "SELECT ref, loan_name FROM t"),
        "layout.xml": ("<r><group><data-body><details><root-level-content>%s"
                       "</root-level-content></details></data-body></group></r>"
                       % _text_field("ref", height="20")),
    })


def test_page_header_uses_the_first_row_of_its_page():
    rows = [{"ref": "R%02d" % i, "loan_name": None} for i in range(60)]
    texts_first = _text_positions(NativeRenderer(lambda sql, p: rows).render(_report(), {}))
    page2_first_ref = min((t for p, t, _y in texts_first if p == 1 and t.startswith("R")))
    index = int(page2_first_ref[1:])
    rows[index]["loan_name"] = "HDMF Calamity Loan 1"
    texts = _text_positions(NativeRenderer(lambda sql, p: rows).render(_report(), {}))
    headers = [(p, t) for p, t, _y in texts if t == "HDMF Calamity Loan 1"]
    assert headers == [(1, "HDMF Calamity Loan 1")]


def test_pages_that_start_inside_a_subreport_take_its_page_bands():
    # Java (twg's PHIC letter, 58 remittances over 3 pages): the letterhead
    # (master page header) prints on page 1 only; pages 2 and 3 start while
    # the remittance sub-report prints, take its own empty page header, and
    # their rows begin at the top margin
    prpt, count = _letter_with_long_table(60, page_header=_text_field("title", height="40"))

    def execute_query(sql, params):
        if "FROM lines" in sql:
            return [{"line": "row %02d" % i} for i in range(count)]
        return [{"title": "LETTERHEAD", "footer_text": "end"}]

    texts = _text_positions(NativeRenderer(execute_query).render(prpt, {}))
    pages = max(p for p, _t, _y in texts) + 1
    assert pages >= 2
    # page 0: the page header and the letter body (same field)
    assert sorted(p for p, t, _y in texts if t == "LETTERHEAD") == [0, 0]
    lines = [t for _p, t, _y in texts if t.startswith("row ")]
    assert lines == ["row %02d" % i for i in range(count)]
    # page 1's first row sits at the top margin, not below a 40pt header
    top_y = max(y for p, t, y in texts if p == 1)
    assert top_y > 792 - 72 - 20
