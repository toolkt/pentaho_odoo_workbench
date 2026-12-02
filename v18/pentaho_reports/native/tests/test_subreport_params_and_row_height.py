"""Sub-report parameter mapping and percentage-height detail rows.

Both shapes come from real NextAsia Land bundles:

* ap_voucher.prpt's journal-line sub-report declares
  ``<input-parameter name="id" alias="id"/>`` and queries ``${id}``;
  tk_prs_form.prpt maps ``id`` to ``ids``; check_voucher.prpt imports
  everything with ``name="*"``.
* tk_request_for_quotation.prpt's details band has no height of its own:
  every cell is ``min-height="100%"`` + ``dynamic-height="true"``, so the
  row is as tall as its tallest wrapped cell.
"""
import io
import zipfile

from pypdf import PdfReader
from reportlab.pdfgen import canvas as rl_canvas

from native.bundle import PrptBundle
from native.painter import Painter
from native.renderer import NativeRenderer, _band_height


def _make_prpt(parts: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _sql_datasource_part(query_name: str, sql: str) -> str:
    return (
        "<sql-datasource><query-definitions>"
        '<query name="%s"><static-query>%s</static-query></query>'
        "</query-definitions></sql-datasource>" % (query_name, sql)
    )


def _text_field(field, x=0, y=0, width=200, height="12", extra_styles=""):
    return (
        '<text-field field="%s"><element-style>'
        '<spatial-styles x="%s" y="%s" min-width="%s" min-height="%s"/>%s'
        "</element-style></text-field>" % (field, x, y, width, height, extra_styles)
    )


def _details_layout(content: str) -> str:
    return (
        "<r><group><data-body><details><root-level-content>%s"
        "</root-level-content></details></data-body></group></r>" % content
    )


def _master_with_subreport(mapping_xml: str, sub_sql: str, sub_field: str) -> bytes:
    """Master report: one details row per master record, each embedding a sub-report."""
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Master"/></r>',
        "datasources/ds.xml": _sql_datasource_part(
            "Master", "SELECT id, name FROM master WHERE id IN (${ids})"),
        "layout.xml": _details_layout(
            _text_field("name")
            + '<sub-report href="/subreport/content.xml"><element-style>'
              '<spatial-styles x="0" y="14" min-width="200" min-height="12"/>'
              "</element-style></sub-report>"),
        "subreport/styles.xml": "<r/>",
        "subreport/datadefinition.xml": (
            "<r>%s<data-source report-query=\"Lines\"/></r>" % mapping_xml),
        "subreport/datasources/ds.xml": _sql_datasource_part("Lines", sub_sql),
        "subreport/layout.xml": _details_layout(_text_field(sub_field)),
    })


def _pdf_text(data: bytes) -> str:
    assert data.startswith(b"%PDF")
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)


MASTER_ROWS = [{"id": 7, "name": "Bill Seven"}, {"id": 8, "name": "Bill Eight"}]


# ── sub-report parameter mapping ─────────────────────────────

def test_input_parameter_mapping_is_parsed():
    prpt = _master_with_subreport(
        '<parameter-mapping><input-parameter name="id" alias="ids"/>'
        '<input-parameter name="*" alias="*"/></parameter-mapping>',
        "SELECT 1", "line")
    sub = PrptBundle.from_bytes(prpt).group.details.elements[1].subreport
    assert sub.input_mappings == [("id", "ids"), ("*", "*")]


def test_subreport_receives_master_row_field_per_row():
    # ap_voucher.prpt shape: name="id" alias="id", sub-report SQL uses ${id}
    prpt = _master_with_subreport(
        '<parameter-mapping><input-parameter name="id" alias="id"/></parameter-mapping>',
        "SELECT line FROM lines WHERE move_id = (${id})", "line")
    sub_params = []

    def execute_query(sql, params):
        if "FROM lines" in sql:
            sub_params.append(list(params))
            return [{"line": "line-of-%s" % params[0]}]
        return [dict(r) for r in MASTER_ROWS]

    text = _pdf_text(NativeRenderer(execute_query).render(prpt, {"ids": [7, 8]}))
    assert "line-of-7" in text
    assert "line-of-8" in text
    # each master row runs the sub-report query with its own id (the
    # measure and paint passes share one cached result per parameter set)
    assert sorted(set(map(tuple, sub_params))) == [(7,), (8,)]


def test_subreport_alias_overrides_reserved_parameter():
    # tk_prs_form.prpt shape: master "id" is passed in as the sub-report's
    # "ids" — it must not see the top-level multi-record ids list
    prpt = _master_with_subreport(
        '<parameter-mapping><input-parameter name="id" alias="ids"/></parameter-mapping>',
        "SELECT line FROM lines WHERE req_id IN (${ids})", "line")
    sub_params = []

    def execute_query(sql, params):
        if "FROM lines" in sql:
            sub_params.append(list(params))
            return [{"line": "lines-for-%s" % ",".join(map(str, params))}]
        return [dict(r) for r in MASTER_ROWS]

    text = _pdf_text(NativeRenderer(execute_query).render(prpt, {"ids": [7, 8]}))
    assert "lines-for-7" in text and "lines-for-8" in text
    assert "lines-for-7,8" not in text
    assert all(len(p) == 1 for p in sub_params)


def test_subreport_wildcard_imports_master_fields():
    # check_voucher.prpt shape: name="*" alias="*"
    prpt = _master_with_subreport(
        '<parameter-mapping><input-parameter name="*" alias="*"/></parameter-mapping>',
        "SELECT label FROM lines WHERE partner = ${name} AND move_id IN (${ids})", "label")

    def execute_query(sql, params):
        if "FROM lines" in sql:
            return [{"label": "%s/%s" % (params[0], params[1])}]
        return [dict(r) for r in MASTER_ROWS]

    text = _pdf_text(NativeRenderer(execute_query).render(prpt, {"ids": [7, 8]}))
    # ${name} comes from the master row; ${ids} is still the reserved list
    assert "Bill Seven/7" in text
    assert "Bill Eight/7" in text


def test_subreport_mapping_with_unknown_source_passes_null():
    prpt = _master_with_subreport(
        '<parameter-mapping><input-parameter name="partner_id" alias="partner_id"/>'
        "</parameter-mapping>",
        "SELECT line FROM lines WHERE partner_id = ${partner_id}", "line")
    seen = []

    def execute_query(sql, params):
        if "FROM lines" in sql:
            seen.append(list(params))
            return []
        return [dict(r) for r in MASTER_ROWS]

    NativeRenderer(execute_query).render(prpt, {"ids": [7, 8]})  # no KeyError
    assert seen and all(p == [None] for p in seen)


def test_subreport_without_mapping_keeps_top_level_parameters():
    prpt = _master_with_subreport("", "SELECT line FROM lines WHERE move_id IN (${ids})", "line")
    seen = []

    def execute_query(sql, params):
        if "FROM lines" in sql:
            seen.append(list(params))
            return [{"line": "shared"}]
        return [dict(r) for r in MASTER_ROWS]

    NativeRenderer(execute_query).render(prpt, {"ids": [7, 8]})
    assert seen and all(p == [7, 8] for p in seen)


# ── percentage-height, dynamic-height detail rows ────────────

PCT_CELL_STYLES = (
    '<border-styles padding-top="5" padding-bottom="5"/>'
    '<content-styles dynamic-height="true"/>'
)


def _pct_row_prpt() -> bytes:
    cells = (
        _text_field("product", x=0, width=80, height="100%", extra_styles=PCT_CELL_STYLES)
        + _text_field("qty", x=80, width=40, height="100%", extra_styles=PCT_CELL_STYLES)
    )
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Lines"/></r>',
        "datasources/ds.xml": _sql_datasource_part("Lines", "SELECT product, qty FROM l"),
        "layout.xml": _details_layout(cells),
    })


def _painter():
    return Painter(rl_canvas.Canvas(io.BytesIO(), pagesize=(612, 792)), 792)


def test_dynamic_percent_height_cells_give_the_row_a_height():
    details = PrptBundle.from_bytes(_pct_row_prpt()).group.details
    short = _band_height(details, _painter(), {"product": "Door knob", "qty": "2"})
    assert short > 10  # one text line + 5pt top/bottom padding, not 0
    long_row = {"product": "A very long product description that wraps " * 3, "qty": "2"}
    assert _band_height(details, _painter(), long_row) > short


def test_non_dynamic_percent_height_cell_takes_its_text_height():
    # checked against the Java server (twg's receiving report, 2026-12-02):
    # a details band of non-dynamic min-height="100%" cells prints one text
    # line tall, not 0 (0 printed the next band over the line)
    prpt = _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": "<r/>",
        "layout.xml": _details_layout(_text_field("product", height="100%")),
    })
    details = PrptBundle.from_bytes(prpt).group.details
    assert _band_height(details, _painter(), {"product": "Door knob"}) == 10.0
    assert _band_height(details, _painter(), {"product": None}) == 0.0


def test_percent_height_rows_do_not_overlap():
    rows = [{"product": "ROW-ONE", "qty": "1"}, {"product": "ROW-TWO", "qty": "2"},
            {"product": "ROW-THREE", "qty": "3"}]
    out = NativeRenderer(lambda sql, params: [dict(r) for r in rows]).render(
        _pct_row_prpt(), {"ids": [1]})

    ys = {}

    def visitor(text, cm, tm, font_dict, font_size):
        if text.strip().startswith("ROW-"):
            ys[text.strip()] = tm[5]

    PdfReader(io.BytesIO(out)).pages[0].extract_text(visitor_text=visitor)
    assert set(ys) == {"ROW-ONE", "ROW-TWO", "ROW-THREE"}
    # PDF y grows upwards: each row sits strictly below the previous one
    assert ys["ROW-ONE"] > ys["ROW-TWO"] > ys["ROW-THREE"]


# ── details header/footer, watermark, empty report ───────────
#
# Benchmarked against the Java engine on the same database:
# tk_purchase_order_form.prpt prints "** Nothing Follows **" and GRAND TOTAL
# from <details-footer>; delivery_receipt_owner.prpt draws its whole line
# grid and signature block in the <watermark> band; check_voucher.prpt with
# no matching record comes back from Java as one blank page.

def _label(text, x=0, y=0, width=200, height=12):
    return (
        '<label><element-style><spatial-styles x="%s" y="%s" min-width="%s" min-height="%s"/>'
        "</element-style><value>%s</value></label>" % (x, y, width, height, text)
    )


def _prpt_with_detail_bands(details_header="", details_footer="", watermark="", wrapped=False):
    # Report Designer writes details-header/footer elements directly under
    # the section tag; `wrapped` exercises the <root-level-content> form too
    wrap = (lambda s: "<root-level-content>%s</root-level-content>" % s) if wrapped else (lambda s: s)
    return _make_prpt({
        "styles.xml": "<r><watermark>%s</watermark></r>" % watermark,
        "datadefinition.xml": '<r><data-source report-query="Lines"/></r>',
        "datasources/ds.xml": _sql_datasource_part("Lines", "SELECT product FROM l"),
        "layout.xml": (
            "<r><group><data-body>"
            "<details-header>%s</details-header>"
            "<details><root-level-content>%s</root-level-content></details>"
            "<details-footer>%s</details-footer>"
            "</data-body></group></r>"
            % (wrap(details_header), _text_field("product"), wrap(details_footer))
        ),
    })


def test_details_header_and_footer_are_parsed():
    for wrapped in (False, True):
        prpt = _prpt_with_detail_bands(_label("QTY HEADER"), _text_field("grand_total"), wrapped=wrapped)
        group = PrptBundle.from_bytes(prpt).group
        assert group.details_header.elements[0].value == "QTY HEADER"
        assert group.details_footer.elements[0].field == "grand_total"


def test_details_footer_prints_once_after_the_rows():
    rows = [{"product": "LINE-A", "grand_total": "99.00"}, {"product": "LINE-B", "grand_total": "99.00"}]
    prpt = _prpt_with_detail_bands(_label("ITEMS"), _label("** Nothing Follows **")
                                   + _text_field("grand_total", y=12))
    out = NativeRenderer(lambda sql, params: [dict(r) for r in rows]).render(prpt, {"ids": [1]})
    text = _pdf_text(out)
    assert text.count("ITEMS") == 1
    assert text.count("Nothing Follows") == 1
    assert text.count("99.00") == 1
    assert text.index("ITEMS") < text.index("LINE-A") < text.index("LINE-B") < text.index("Nothing Follows")


def test_details_header_and_footer_skip_when_no_rows():
    prpt = _prpt_with_detail_bands(_label("ITEMS"), _label("Nothing Follows"))
    text = _pdf_text(NativeRenderer(lambda sql, params: []).render(prpt, {"ids": [1]}))
    assert "ITEMS" not in text and "Nothing Follows" not in text


def test_watermark_band_is_painted_on_every_page():
    rows = [{"product": "LINE-%03d" % i} for i in range(120)]  # 12pt rows → 2 letter pages
    prpt = _prpt_with_detail_bands(watermark=_label("PARTICULARS", y=0))
    reader = PdfReader(io.BytesIO(NativeRenderer(lambda sql, params: [dict(r) for r in rows]).render(
        prpt, {"ids": [1]})))
    assert len(reader.pages) >= 2
    assert all("PARTICULARS" in p.extract_text() for p in reader.pages)


def test_watermark_is_painted_when_the_query_returns_nothing():
    prpt = _prpt_with_detail_bands(watermark=_label("SIGNATURE OVER PRINTED NAME"))
    text = _pdf_text(NativeRenderer(lambda sql, params: []).render(prpt, {"ids": [1]}))
    assert "SIGNATURE OVER PRINTED NAME" in text


def test_report_with_nothing_to_draw_is_one_blank_page():
    prpt = _prpt_with_detail_bands()
    out = NativeRenderer(lambda sql, params: []).render(prpt, {"ids": [0]})
    assert len(PdfReader(io.BytesIO(out)).pages) == 1


# ── fonts, visibility, text-field numbers (Java engine parity) ──
#
# The Java engine writes "Arial" as the base-14 Helvetica (not embedded) and
# inherits text styles from the enclosing band; ap_voucher.prpt hides its
# signature band and "Bill Due" with visible="false"; tk_stock_move.prpt's
# quantity is a text-field whose numeric(…,2) value Java prints as "2.00".

def _band_prpt(band_style, elements):
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": "<r/>",
        "layout.xml": (
            "<r><report-header><root-level-content>"
            "<element-style>%s</element-style>%s"
            "</root-level-content></report-header></r>" % (band_style, elements)
        ),
    })


def _pdf_fonts(data: bytes) -> set:
    fonts = set()
    for page in PdfReader(io.BytesIO(data)).pages:
        for font in page["/Resources"]["/Font"].values():
            fonts.add(str(font.get_object()["/BaseFont"]))
    return fonts


def test_arial_renders_as_base14_helvetica_like_the_java_engine():
    from native import fonts
    assert fonts.resolve("Arial") == "Helvetica"
    assert fonts.resolve("Arial", bold=True) == "Helvetica-Bold"
    out = NativeRenderer(lambda sql, params: []).render(
        _band_prpt('<text-styles font-face="Arial"/>', _label("Hello")), {"ids": [1]})
    assert _pdf_fonts(out) == {"/Helvetica"}


def test_elements_inherit_text_styles_from_their_band():
    prpt = _band_prpt(
        '<text-styles font-face="Arial" font-size="8" bold="true"/>',
        _label("inherits")
        + '<label><element-style><spatial-styles x="0" y="20" min-width="200" min-height="12"/>'
          '<text-styles bold="false" font-size="12"/></element-style><value>overrides</value></label>')
    band = PrptBundle.from_bytes(prpt).report_header
    inherits, overrides = band.elements
    assert (inherits.style.font_face, inherits.style.font_size, inherits.style.bold) == ("Arial", 8.0, True)
    assert (overrides.style.font_face, overrides.style.font_size, overrides.style.bold) == ("Arial", 12.0, False)


def test_nested_band_passes_inherited_font_down():
    prpt = _band_prpt(
        '<text-styles font-face="Arial"/>',
        "<band><element-style><spatial-styles x='0' y='0' min-width='200' min-height='20'/>"
        "</element-style>%s</band>" % _label("deep"))
    deep = PrptBundle.from_bytes(prpt).report_header.elements[0].elements[0]
    assert deep.style.font_face == "Arial"


def test_invisible_elements_and_bands_are_not_drawn_and_take_no_space():
    hidden_label = (
        '<label><element-style><common-styles visible="false"/>'
        '<spatial-styles x="0" y="40" min-width="200" min-height="12"/></element-style>'
        "<value>Bill Due</value></label>")
    hidden_band = (
        "<band><element-style><common-styles visible=\"false\"/>"
        '<spatial-styles x="0" y="60" min-width="200" min-height="40"/></element-style>'
        "%s</band>" % _label("Verified By:"))
    prpt = _band_prpt("", _label("Shown") + hidden_label + hidden_band)
    band = PrptBundle.from_bytes(prpt).report_header
    assert _band_height(band, _painter(), {}) == 12.0
    text = _pdf_text(NativeRenderer(lambda sql, params: []).render(prpt, {"ids": [1]}))
    assert "Shown" in text
    assert "Bill Due" not in text and "Verified By" not in text


def test_text_field_prints_numbers_like_java_string_value():
    from decimal import Decimal
    from native.formats import format_text_value
    assert format_text_value(Decimal("2.00")) == "2.00"
    assert format_text_value(Decimal("1234.5")) == "1234.5"
    assert format_text_value(7) == "7"
    assert format_text_value(2.0) == "2.0"
    assert format_text_value(12345678.0) == "1.2345678E7"
    assert format_text_value("already text") == "already text"
    assert format_text_value(None) == ""


def test_text_field_numeric_value_keeps_database_scale():
    from decimal import Decimal
    prpt = _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Moves"/></r>',
        "datasources/ds.xml": _sql_datasource_part("Moves", "SELECT quantity FROM stock_move"),
        "layout.xml": _details_layout(_text_field("quantity")),
    })
    out = NativeRenderer(lambda sql, params: [{"quantity": Decimal("2.00")}]).render(prpt, {"ids": [1]})
    assert "2.00" in _pdf_text(out)


# ── inline band layout (ap_voucher.prpt "Bill Total : Php 90.00") ──

def _inline_total_prpt(alignment="right"):
    band = (
        "<band><element-style>"
        '<band-styles layout="inline"/><border-styles padding-right="5"/>'
        '<common-styles alignment="%s"/>'
        '<spatial-styles x="0" y="0" min-width="100%%" min-height="20"/>'
        '<text-styles font-face="Arial" font-size="10"/>'
        "</element-style>"
        '<label><element-style><spatial-styles min-height="20"/><text-styles bold="true"/>'
        "</element-style><value>Bill Total : Php </value></label>"
        '<number-field field="total" format-string="#,##0.00;(#,##0.00)"><element-style>'
        '<spatial-styles min-height="20"/><text-styles bold="true"/></element-style></number-field>'
        "</band>" % alignment
    )
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Bill"/></r>',
        "datasources/ds.xml": _sql_datasource_part("Bill", "SELECT total FROM bill"),
        "layout.xml": "<r><report-footer><root-level-content>%s</root-level-content></report-footer></r>" % band,
    })


def _text_runs(data: bytes):
    runs = []

    def visitor(text, cm, tm, font_dict, font_size):
        if text.strip():
            runs.append((text.strip(), tm[4], tm[5]))

    PdfReader(io.BytesIO(data)).pages[0].extract_text(visitor_text=visitor)
    return runs


def test_percent_min_width_is_parsed():
    band_el = PrptBundle.from_bytes(_inline_total_prpt()).report_footer.elements[0]
    assert band_el.style.layout == "inline"
    assert band_el.style.width_pct == 100.0


def test_inline_band_lays_children_out_on_one_right_aligned_line():
    out = NativeRenderer(lambda sql, params: [{"total": 90}]).render(_inline_total_prpt(), {"ids": [1]})
    text = _pdf_text(out)
    assert "Bill Total : Php" in text and "90.00" in text
    runs = dict((t, (x, y)) for t, x, y in _text_runs(out))
    label_x, label_y = runs["Bill Total : Php"]
    total_x, total_y = runs["90.00"]
    assert label_y == total_y                 # one line, not one character per line
    assert label_x < total_x                  # label first, amount after it
    assert total_x > 612 - 5 - 40             # pushed against the right edge (letter, no margins)


def test_inline_band_left_alignment_starts_at_the_band_origin():
    out = NativeRenderer(lambda sql, params: [{"total": 90}]).render(
        _inline_total_prpt("left"), {"ids": [1]})
    runs = dict((t, (x, y)) for t, x, y in _text_runs(out))
    assert runs["Bill Total : Php"][0] < 5


def test_row_band_places_children_side_by_side_by_their_widths():
    # ap_voucher.prpt journal-line header: layout="row", labels carry only
    # min-width (Analytic even has a stale x the row layout ignores)
    labels = "".join(
        '<label><element-style><spatial-styles %s min-width="%s" min-height="20"/></element-style>'
        "<value>%s</value></label>" % (extra, w, text)
        for text, w, extra in [("Acct", 104, ""), ("Account", 180, ""), ("Debit", 70, ""),
                               ("Analytic", 145, 'x="400" y="0"')])
    band = ("<band><element-style><band-styles layout=\"row\"/>"
            '<spatial-styles min-width="100%%" min-height="20"/></element-style>%s</band>' % labels)
    out = NativeRenderer(lambda sql, params: []).render(_band_prpt("", band), {"ids": [1]})
    xs = dict((t, x) for t, x, _y in _text_runs(out))
    assert xs["Acct"] < 5
    assert abs(xs["Account"] - 104) < 1
    assert abs(xs["Debit"] - 284) < 1
    assert abs(xs["Analytic"] - 354) < 1


# ── sub-report placement + style formulas (tk_prs_form.prpt signatures) ──
#
# The department-head signature sub-report element has no placement of its
# own; the Java engine places it by the sub-report's root style (y=12), which
# lines its signature line up with the footer's budget/COO/CEO lines. The CEO
# line's border style is a formula: IF(ISBLANK([ceo]); "none"; "solid"), and
# the query returns '' (not NULL) for an unsigned PRS, so Java draws it.

def _footer_with_unplaced_subreport(root_y="12"):
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": "<r/>",
        "layout.xml": (
            "<r><report-footer><root-level-content>"
            '<sub-report href="/subreport/content.xml"/>'
            "</root-level-content></report-footer></r>"),
        "subreport/styles.xml": "<r/>",
        "subreport/datadefinition.xml": "<r/>",
        "subreport/layout.xml": (
            '<r><element-style><spatial-styles x="4" y="%s" min-width="100" min-height="20"/>'
            "</element-style></r>" % root_y),
    })


def test_unplaced_subreport_uses_its_root_style_position():
    sub_el = PrptBundle.from_bytes(_footer_with_unplaced_subreport()).report_footer.elements[0]
    assert (sub_el.style.x, sub_el.style.y) == (4.0, 12.0)


def test_placed_subreport_keeps_its_own_y():
    prpt = _master_with_subreport("", "SELECT 1", "line")  # element has spatial-styles y=14
    sub_el = PrptBundle.from_bytes(prpt).group.details.elements[1]
    assert sub_el.style.y == 14.0


def test_formula_evaluator():
    from native.formula import FormulaError, evaluate
    blank = '=IF(ISBLANK([ceo]); "none"; "solid")'
    assert evaluate(blank, {"ceo": None}) == "none"
    assert evaluate(blank, {"ceo": ""}) == "solid"        # '' is not blank in Pentaho
    assert evaluate(blank, {"ceo": "Juan"}) == "solid"
    payee = '=IF([payee]="";"false";"true")'
    assert evaluate(payee, {"payee": ""}) == "false"
    assert evaluate(payee, {"payee": None}) == "false"
    assert evaluate(payee, {"payee": "ACME"}) == "true"
    assert evaluate('=IF(AND(NOT([a]="x"), [b]<>""), "y", "n")', {"a": "z", "b": "q"}) == "y"
    import pytest
    with pytest.raises(FormulaError):
        evaluate("=SUMIF([a]; 1)", {"a": 1})


def _label_with_formula(expression_xml, border_xml='<border-styles border-top-width="0.5"/>'):
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Q"/></r>',
        "datasources/ds.xml": _sql_datasource_part("Q", "SELECT ceo, payee FROM prs"),
        "layout.xml": (
            "<r><report-header><root-level-content>"
            '<text-field field="ceo"><element-style>%s'
            '<spatial-styles x="0" y="0" min-width="120" min-height="20"/></element-style>%s</text-field>'
            '<label><element-style><spatial-styles x="0" y="30" min-width="120" min-height="20"/>'
            '</element-style><value>PAYEE</value>'
            '<style-expression style-key="visible" formula="=IF([payee]=&quot;&quot;;&quot;false&quot;;&quot;true&quot;)"/>'
            "</label></root-level-content></report-header></r>" % (border_xml, expression_xml)),
    })


CEO_BORDER = ('<style-expression style-key="border-top-style" '
              'formula="=IF(ISBLANK([ceo]); &quot;none&quot;; &quot;solid&quot;)"/>')


def _draws_line(out: bytes) -> bool:
    content = PdfReader(io.BytesIO(out)).pages[0].get_contents().get_data()
    return b" l" in content or b"\nl" in content


def test_border_style_formula_draws_line_for_empty_string():
    prpt = _label_with_formula(CEO_BORDER)
    el = PrptBundle.from_bytes(prpt).report_header.elements[0]
    assert el.style_expressions == [("border-top-style", '=IF(ISBLANK([ceo]); "none"; "solid")')]
    assert _draws_line(NativeRenderer(lambda s, p: [{"ceo": "", "payee": "X"}]).render(prpt, {"ids": [1]}))
    assert not _draws_line(NativeRenderer(lambda s, p: [{"ceo": None, "payee": "X"}]).render(prpt, {"ids": [1]}))


def test_visible_formula_hides_element_per_row():
    prpt = _label_with_formula("")
    assert "PAYEE" in _pdf_text(NativeRenderer(lambda s, p: [{"ceo": "a", "payee": "ACME"}]).render(prpt, {"ids": [1]}))
    assert "PAYEE" not in _pdf_text(NativeRenderer(lambda s, p: [{"ceo": "a", "payee": ""}]).render(prpt, {"ids": [1]}))


# ── an invisible sub-report ──────────────────────────────────

def test_subreport_with_invisible_root_style_prints_nothing():
    # a statement of account (a v19 client) keeps a hidden duplicate of its
    # totals as a sub-report whose layout.xml root style is visible="false"
    prpt = _master_with_subreport("", "SELECT line FROM lines", "line")
    parts = {}
    with zipfile.ZipFile(io.BytesIO(prpt)) as zf:
        for name in zf.namelist():
            parts[name] = zf.read(name)
    parts["subreport/layout.xml"] = (
        '<r><element-style><common-styles visible="false"/></element-style>'
        + parts["subreport/layout.xml"].decode()[3:])
    hidden = _make_prpt(parts)

    def execute_query(sql, params):
        if "FROM lines" in sql:
            return [{"line": "hidden-line"}]
        return [dict(r) for r in MASTER_ROWS]

    assert "hidden-line" in _pdf_text(NativeRenderer(execute_query).render(prpt, {"ids": [7, 8]}))
    text = _pdf_text(NativeRenderer(execute_query).render(hidden, {"ids": [7, 8]}))
    assert "hidden-line" not in text
    assert "Bill Seven" in text


# ── a sub-report written beside a section's root-level-content ───

def test_subreport_after_root_level_content_prints_below_it():
    # a v19 client's (twg) receiving report: the line items are a sub-report
    # that Report Designer writes as a sibling AFTER the details section's
    # <root-level-content>, not inside it. It was dropped: no line printed.
    prpt = _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Master"/></r>',
        "datasources/ds.xml": _sql_datasource_part(
            "Master", "SELECT id, name FROM master WHERE id IN (${ids})"),
        "layout.xml": (
            "<r><group><data-body><details><root-level-content>%s</root-level-content>"
            '<sub-report href="/subreport/content.xml">'
            '<input-parameter master-fieldname="*" detail-fieldname="*"/></sub-report>'
            "</details></data-body></group>"
            "<report-footer><root-level-content>%s</root-level-content></report-footer></r>"
            % (_text_field("name"), _text_field("footer_text"))),
        "subreport/styles.xml": "<r/>",
        "subreport/datadefinition.xml": (
            '<r><parameter-mapping><input-parameter name="*" alias="*"/></parameter-mapping>'
            '<data-source report-query="Lines"/></r>'),
        "subreport/datasources/ds.xml": _sql_datasource_part(
            "Lines", "SELECT line FROM lines WHERE master_id = ${id}"),
        "subreport/layout.xml": _details_layout(_text_field("line")),
    })

    def execute_query(sql, params):
        if "FROM lines" in sql:
            return [{"line": "5 LONG SPAN ROOF of %s" % params[0]}]
        return [dict(MASTER_ROWS[0], footer_text="Remarks")]

    out = NativeRenderer(execute_query).render(prpt, {"ids": [7]})
    lines = [l.strip() for l in _pdf_text(out).splitlines() if l.strip()]
    assert lines == ["Bill Seven", "5 LONG SPAN ROOF of 7", "Remarks"]


def test_empty_subreport_keeps_its_root_min_height():
    # twg's PHIC letters: the remittance sub-report's root style has
    # min-height="20"; with no remittances Java still takes those 20pt
    # before the next band (the letter's footer sat 20pt higher natively)
    def make(root_min_height):
        return _make_prpt({
            "styles.xml": "<r/>",
            "datadefinition.xml": "<r/>",
            "layout.xml": (
                "<r><report-header><root-level-content>"
                '<sub-report href="/subreport/content.xml"/>'
                "</root-level-content></report-header></r>"),
            "subreport/styles.xml": "<r/>",
            "subreport/datadefinition.xml": '<r><data-source report-query="Lines"/></r>',
            "subreport/datasources/ds.xml": _sql_datasource_part("Lines", "SELECT line FROM lines"),
            "subreport/layout.xml": (
                '<r><element-style><spatial-styles x="0" y="0" min-width="400" '
                'min-height="%s"/></element-style>%s</r>' % (
                    root_min_height,
                    _details_layout(_text_field("line"))[3:-4])),
        })
    painter = Painter(rl_canvas.Canvas(io.BytesIO()), 792)
    renderer = NativeRenderer(lambda sql, params: [])
    emitter = renderer._subreport_emitter({})
    for min_h, expected in (("20", 20.0), ("0", 0.0)):
        band = PrptBundle.from_bytes(make(min_h)).report_header
        sub = band.elements[0].subreport
        assert emitter(sub, painter, 0, 0, {}) == expected
        assert emitter.measure(sub, 0, {}, lambda b, row, inner: 0.0) == expected


def _receiving_report(cells_dynamic=False):
    # twg's receiving report: the line sub-report sits beside the details'
    # root-level-content; its root style draws the table's left, bottom and
    # right borders; its cells are min-height="100%" (not dynamic-height)
    dyn = '<content-styles dynamic-height="true"/>' if cells_dynamic else ""
    cell = ('<text-field field="product"><element-style>%s<spatial-styles x="51" y="0" '
            'min-width="300" min-height="100%%"/><text-styles font-face="Arial" font-size="10"/>'
            '</element-style></text-field>' % dyn)
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Master"/></r>',
        "datasources/ds.xml": _sql_datasource_part("Master", "SELECT id FROM master"),
        "layout.xml": (
            "<r><group><data-body><details><root-level-content>%s</root-level-content>"
            '<sub-report href="/subreport/content.xml"/></details></data-body></group>'
            "<report-footer><root-level-content>%s</root-level-content></report-footer></r>"
            % (_text_field("id"), _text_field("footer_text"))),
        "subreport/styles.xml": "<r/>",
        "subreport/datadefinition.xml": '<r><data-source report-query="Lines"/></r>',
        "subreport/datasources/ds.xml": _sql_datasource_part("Lines", "SELECT product FROM lines"),
        "subreport/layout.xml": (
            '<r><element-style><border-styles border-left-width="0.5" border-bottom-width="0.5" '
            'border-right-width="0.5" border-left-style="solid" border-bottom-style="solid" '
            'border-right-style="solid"/><spatial-styles x="0" y="0" min-width="100" '
            'min-height="100%%"/></element-style>%s</r>' % _details_layout(cell)[3:-4]),
    })


class _BorderRecorder(Painter):
    def __init__(self):
        Painter.__init__(self, rl_canvas.Canvas(io.BytesIO(), pagesize=(612, 792)), 792)
        self.border_boxes = []
        self.texts = []

    def draw_borders(self, box, style):
        if style.borders:
            self.border_boxes.append((box, sorted(style.borders)))
        Painter.draw_borders(self, box, style)

    def draw_text(self, box, text, style):
        self.texts.append((text, box))
        Painter.draw_text(self, box, text, style)


def test_percent_height_text_in_a_canvas_band_takes_its_text_height():
    from native.renderer import _element_height
    sub = PrptBundle.from_bytes(_receiving_report()).group.details.elements[-1].subreport
    cell = sub.group.details.elements[0]
    assert cell.style.height_pct == 100.0 and not cell.style.dynamic_height
    height = _element_height(cell, _BorderRecorder(), {"product": "LONG SPAN ROOF"})
    assert 10.0 <= height <= 12.0  # one 10pt line, as the Java server's 11pt row


def test_subreport_root_borders_are_painted_and_push_the_footer_down():
    def execute_query(sql, params):
        if "FROM lines" in sql:
            return [{"product": "LONG SPAN ROOF"}]
        return [{"id": "CMO/IN/6", "footer_text": "Remarks"}]

    import native.renderer as R
    recorder = _BorderRecorder()
    original = R.Painter
    R.Painter = lambda c, h: recorder
    try:
        NativeRenderer(execute_query).render(_receiving_report(), {"ids": [1]})
    finally:
        R.Painter = original
    boxes = [b for b, sides in recorder.border_boxes if sides == ["bottom", "left", "right"]]
    assert len(boxes) == 1
    x, y, w, h = boxes[0]
    assert w == 612 and 10.0 <= h <= 12.0  # the section's width, one text line tall
    product_y = [b[1] for t, b in recorder.texts if t == "LONG SPAN ROOF"][0]
    remarks_y = [b[1] for t, b in recorder.texts if t == "Remarks"][0]
    assert remarks_y >= y + h > product_y


def _letter_with_long_table(rows: int, page_header: str = "") -> bytes:
    # twg's PHIC letters: the report header is a block of [the letter body,
    # the remittance sub-report]; with 10+ rows the table reaches the page
    # footer. Java flows the sub-report's rows onto the next page.
    body = ('<band><element-style><spatial-styles x="0" y="0" min-width="400" '
            'min-height="200"/></element-style>%s</band>' % _text_field("title", height="20"))
    return _make_prpt({
        "styles.xml": ('<r><page-definition pageformat="LETTER" orientation="portrait" '
                       'margin-top="72" margin-left="72" margin-bottom="72" margin-right="72"/>'
                       '<page-header>%s</page-header></r>' % page_header),
        "datadefinition.xml": '<r><data-source report-query="Master"/></r>',
        "datasources/ds.xml": _sql_datasource_part("Master", "SELECT title FROM master"),
        # as Report Designer writes it: the sub-report is a sibling after
        # the section's root-level-content (the parser stacks them as a block)
        "layout.xml": ('<r><report-header><root-level-content>%s</root-level-content>'
                       '<sub-report href="/subreport/content.xml"/>'
                       '</report-header><report-footer><root-level-content>%s'
                       '</root-level-content></report-footer></r>'
                       % (body, _text_field("footer_text", height="12"))),
        "subreport/styles.xml": "<r/>",
        "subreport/datadefinition.xml": '<r><data-source report-query="Lines"/></r>',
        "subreport/datasources/ds.xml": _sql_datasource_part("Lines", "SELECT line FROM lines"),
        "subreport/layout.xml": _details_layout(_text_field("line", height="20")),
    }), rows


def _text_positions(pdf: bytes):
    """[(page index, text, y)] of every text run."""
    from pypdf import PdfReader
    out = []
    for index, page in enumerate(PdfReader(io.BytesIO(pdf)).pages):
        def visit(text, cm, tm, font_dict, font_size, index=index):
            if text.strip():
                out.append((index, text.strip(), tm[5] * cm[3] + cm[5]))
        page.extract_text(visitor_text=visit)
    return out


def test_a_long_subreport_in_a_block_report_header_flows_over_pages():
    prpt, count = _letter_with_long_table(60)

    def execute_query(sql, params):
        if "FROM lines" in sql:
            return [{"line": "row %02d" % i} for i in range(count)]
        return [{"title": "CERTIFICATION", "footer_text": "Computer generated"}]

    texts = _text_positions(NativeRenderer(execute_query).render(prpt, {}))
    lines = [t for _p, t, _y in texts if t.startswith("row ")]
    assert lines == ["row %02d" % i for i in range(count)]  # each once, in order
    assert max(p for p, _t, _y in texts) >= 1
    # nothing printed into the bottom margin (PDF y grows upward)
    assert min(y for _p, _t, y in texts) >= 72 - 1
    # the letter body prints once, the footer after the last row
    assert [t for _p, t, _y in texts].count("CERTIFICATION") == 1
    last_row_page = [p for p, t, _y in texts if t == "row %02d" % (count - 1)][0]
    footer_page = [p for p, t, _y in texts if t == "Computer generated"][0]
    assert footer_page >= last_row_page


def test_a_row_whose_fields_are_all_null_takes_no_space():
    # twg's payslip: the earnings query LEFT JOINs, so a payslip without
    # earnings gives one row of NULLs. Probed on the Java server: that row
    # takes no space ("Total Earnings" sits where it does with no rows); a
    # row with one value, or with an empty string, takes its full height
    from native.renderer import _band_height
    cells = (_text_field("description", x=0, width=100, height="13.392")
             + _text_field("amount", x=124, width=100, height="13.392"))
    details = PrptBundle.from_bytes(_make_prpt({
        "styles.xml": "<r/>", "datadefinition.xml": "<r/>",
        "layout.xml": _details_layout(cells)})).group.details
    painter = Painter(rl_canvas.Canvas(io.BytesIO()), 792)
    assert _band_height(details, painter, {"description": None, "amount": None}) == 0.0
    assert _band_height(details, painter, {"description": None, "amount": 5}) == 13.392
    assert _band_height(details, painter, {"description": "", "amount": None}) == 13.392
    # a label in the band keeps it (not probed: the old behaviour stays)
    labelled = PrptBundle.from_bytes(_make_prpt({
        "styles.xml": "<r/>", "datadefinition.xml": "<r/>",
        "layout.xml": _details_layout(cells + '<label><element-style><spatial-styles x="0" '
                                      'y="0" min-width="50" min-height="10"/></element-style>'
                                      '<value>Static</value></label>')})).group.details
    assert _band_height(labelled, painter, {"description": None, "amount": None}) == 13.392


def test_subreport_root_padding_offsets_its_content():
    # twg's SOA: the closing-paragraph sub-report's root style has
    # padding-top="3"; Java prints the paragraph 3pt below where native did
    def make(padding):
        return _make_prpt({
            "styles.xml": "<r/>", "datadefinition.xml": "<r/>",
            "layout.xml": ("<r><report-header><root-level-content>"
                           '<sub-report href="/subreport/content.xml"/>'
                           "</root-level-content></report-header></r>"),
            "subreport/styles.xml": "<r/>",
            "subreport/datadefinition.xml": '<r><data-source report-query="Lines"/></r>',
            "subreport/datasources/ds.xml": _sql_datasource_part("Lines", "SELECT line FROM lines"),
            "subreport/layout.xml": (
                '<r><element-style><border-styles padding-top="%s" padding-bottom="%s"/>'
                '</element-style>%s</r>' % (padding, padding,
                                            _details_layout(_text_field("line", height="12"))[3:-4])),
        })
    renderer = NativeRenderer(lambda sql, params: [{"line": "Should you find"}])
    emitter = renderer._subreport_emitter({})
    for padding, top in (("0", 0.0), ("3", 3.0)):
        recorder = _BorderRecorder()
        sub = PrptBundle.from_bytes(make(padding)).report_header.elements[0].subreport
        height = emitter(sub, recorder, 0, 100, {})
        assert height == 12.0 + 2 * top
        assert emitter.measure(sub, 0, {}, lambda b, row, inner: 12.0 if b.elements else 0.0) == height
        assert [box[1] for text, box in recorder.texts] == [100 + top]
