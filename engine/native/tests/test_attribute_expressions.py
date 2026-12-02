"""core attribute-expressions: an element's value (or field) from a formula.

Shapes from a v19 client's (twg) BIR sales invoices, rebuilt as synthetic
bundles. The page footer carries number-fields with a static value "0.00",
a field and two attribute-expressions,

    field = IF([tax]=[tax_name1];[amount_untaxed];0)
    value = IF([tax]=[tax_name1];[amount_untaxed];0)

and the watermark carries labels whose text is

    value = IF([tax]=[tax_name3];"Zero-Rated Sales";" ")

The Java engine prints the formula's result: the amount when the condition
holds, "0.00" when it does not, and a blank label (not its design-time text
"Zero Rated") for a " " result. The native engine used to skip every
attribute-expression, so the labels printed stacked on top of each other and
the amounts printed whatever the invoice's tax.
"""
import io
import zipfile
from decimal import Decimal

from pypdf import PdfReader

from native.bundle import PrptBundle
from native.renderer import NativeRenderer, _element_text

CORE = "http://reporting.pentaho.org/namespaces/engine/attributes/core"
HTML = "http://reporting.pentaho.org/namespaces/engine/attributes/html"
STYLE = ('<element-style><spatial-styles x="%s" y="%s" min-width="200" min-height="12"/>'
         '<text-styles font-face="Arial" font-size="9"/></element-style>')


def _expr(name, formula, namespace=CORE):
    return ('<attribute-expression namespace="%s" name="%s" formula="%s"/>'
            % (namespace, name, formula.replace('"', "&quot;")))


ZERO_RATED = _expr("value", '=IF([tax]=[tax_name3];"Zero-Rated Sales";" ")')
VATABLE = '=IF([tax]=[tax_name1];[amount_untaxed];0)'


def _label(text, y, exprs=""):
    return "<label>%s<value>%s</value>%s</label>" % (STYLE % (0, y), text, exprs)


def _number(field, y, exprs, value="0.00", fmt="#,##0.00;(#,##0.00)"):
    return ('<number-field field="%s" format-string="%s">%s<value>%s</value>%s</number-field>'
            % (field, fmt, STYLE % (0, y), value, exprs))


def _report(details="", watermark=""):
    styles = ("<r><watermark>%s</watermark></r>" % watermark) if watermark else "<r/>"
    parts = {
        "styles.xml": styles,
        "datadefinition.xml": '<r><data-source report-query="Q"/></r>',
        "datasources/ds.xml": (
            "<sql-datasource><query-definitions><query name=\"Q\"><static-query>"
            "SELECT * FROM t</static-query></query></query-definitions></sql-datasource>"),
        "layout.xml": (
            "<r><group><data-body><details><root-level-content>%s</root-level-content>"
            "</details></data-body></group></r>" % details),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _text(prpt, row):
    out = NativeRenderer(lambda sql, params: [dict(row)]).render(prpt, {"ids": [1]})
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(out)).pages)


VAT_ROW = {"tax": "VAT 12%", "tax_name1": "VAT 12%", "tax_name2": "VAT Exempt",
           "tax_name3": "Zero Rated", "amount_untaxed": Decimal("248956.38")}
ZERO_ROW = dict(VAT_ROW, tax="Zero Rated")


def _el(prpt):
    return PrptBundle.from_bytes(prpt).group.details.elements[0]


def test_core_value_and_field_expressions_are_parsed():
    prpt = _report(_number("amount_total", 0, _expr("field", VATABLE) + _expr("value", VATABLE)
                           + _expr("class", '="x"', HTML)))
    assert _el(prpt).attribute_expressions == [("field", VATABLE), ("value", VATABLE)]


def test_label_value_formula_replaces_design_time_text():
    prpt = _report(_label("Zero Rated", 0, ZERO_RATED))
    assert "Zero-Rated Sales" in _text(prpt, ZERO_ROW)
    vat = _text(prpt, VAT_ROW)
    assert "Zero" not in vat and "Rated" not in vat


def test_number_field_prints_value_formula_result():
    prpt = _report(_number("amount_untaxed", 0, _expr("field", VATABLE) + _expr("value", VATABLE)))
    assert "248,956.38" in _text(prpt, VAT_ROW)
    zero = _text(prpt, ZERO_ROW)
    assert "0.00" in zero and "248,956.38" not in zero


def test_field_formula_naming_a_column_binds_that_column():
    prpt = _report(_number("amount_untaxed", 0,
                           _expr("field", '=IF([tax]=[tax_name1];"vat_amount";"zero_amount")')))
    row = dict(VAT_ROW, vat_amount=Decimal("12.50"), zero_amount=Decimal("7.25"))
    assert "12.50" in _text(prpt, row)
    assert "7.25" in _text(prpt, dict(row, tax="Zero Rated"))


def test_watermark_label_uses_the_first_row():
    prpt = _report(details=_label("line", 0), watermark=_label("Zero Rated", 300, ZERO_RATED))
    assert "Zero-Rated Sales" in _text(prpt, ZERO_ROW)
    assert "Zero" not in _text(prpt, VAT_ROW)


def test_unsupported_formula_keeps_static_value():
    prpt = _report(_label("Static", 0, _expr("value", '=CONCATENATE([a];"b")')))
    el = _el(prpt)
    assert _element_text(el, {"a": "x"}) == "Static"


def test_null_equals_null_is_false():
    # a credit note: tax, tax_name2 and tax_name3 all NULL — Java prints the
    # labels blank and the amounts 0.00, so [tax]=[tax_name3] is not true
    row = dict(VAT_ROW, tax=None, tax_name2=None, tax_name3=None)
    label = _report(_label("Zero Rated", 0, ZERO_RATED))
    assert "Zero" not in _text(label, row)
    zero_rated = '=IF([tax]=[tax_name3];[amount_untaxed];0)'
    amount = _report(_number("amount_untaxed", 0, _expr("field", zero_rated) + _expr("value", zero_rated)))
    text = _text(amount, row)
    assert "0.00" in text and "248,956.38" not in text


def test_null_value_prints_for_a_null_field():
    # twg's serial-number BIR invoice: footer amounts carry null-value="0.00",
    # which Java prints when the column is NULL
    field = ('<number-field field="residual" format-string="#,##0.00" null-value="0.00">%s'
             '</number-field>' % (STYLE % (0, 0)))
    prpt = _report(field)
    assert PrptBundle.from_bytes(prpt).group.details.elements[0].null_value == "0.00"
    assert "0.00" in _text(prpt, {"residual": None})
    assert "12.50" in _text(prpt, {"residual": Decimal("12.5")})


def test_zero_width_characters_draw_nothing():
    # twg's PHIC letter: a label starting with U+FEFF printed a box (base-14
    # fonts have no glyph for it); Java draws nothing
    prpt = _report(_label("﻿For inquiries", 0) + _number("x", 14, ""))
    out = NativeRenderer(lambda sql, params: [{"x": 1}]).render(prpt, {"ids": [1]})
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(out)).pages)
    assert "For inquiries" in text and "﻿" not in text and "■" not in text


def test_font_size_style_expression_with_len():
    # twg's IAJW BIR invoice: the payment term shrinks to 8pt when longer
    # than 15 characters: style-key="font-size" formula="=IF(LEN([term])>15;8;10)"
    from native.formula import evaluate
    from native.renderer import _row_styled
    assert evaluate("=LEN([t])", {"t": "30 days after"}) == 13
    assert evaluate("=LEN([t])", {"t": None}) == 0
    field = ('<text-field field="term">%s<style-expression style-key="font-size" '
             'formula="=IF(LEN([term])&gt;15;8;10)"/></text-field>' % (STYLE % (0, 0)))
    el = _el(_report(field))
    assert _row_styled(el, {"term": "30 days after Invoice Date"}).style.font_size == 8.0
    assert _row_styled(el, {"term": "COD"}).style.font_size == 10.0
    assert el.style.font_size == 9.0  # the parsed style is not changed
