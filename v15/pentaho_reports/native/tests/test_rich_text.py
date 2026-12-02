"""core:rich-text-type="text/html" and text-styles line-height.

Shapes from a v19 client's (twg) employment and clearance certificates,
rebuilt here with synthetic values: the report SQL builds HTML (<b>name</b>,
<font color="blue"><u>email</u></font>, <p>…</p><br><p>…</p>, one-column
<table><tr><td><br>…</td></tr> paragraphs, <font size="1"> letterheads with
<br>) into text-fields and labels marked rich-text-type="text/html", several
with line-height="20". The engine printed the raw tags.
"""
import io
import zipfile

from pypdf import PdfReader
from reportlab.pdfgen import canvas as rl_canvas

from native import richtext
from native.bundle import PrptBundle
from native.painter import Painter, wrap_text
from native.renderer import NativeRenderer, _band_height

BASE = richtext.Fmt("Arial", 11.0, False, False, False, False, None)


def _texts(lines):
    return ["".join(t for t, _f in line.fragments) for line in lines]


def _fmt_of(lines, word):
    """The format of the fragment holding `word` (same-format runs merge)."""
    for line in lines:
        for text, fmt in line.fragments:
            if word in text.split():
                return fmt
    raise AssertionError("%r not laid out" % word)


# ── parsing and line layout ──────────────────────────────────

def test_inline_tags_style_text_and_never_print():
    html = ('This is to certify that <b>Ms. Ada B. Lovelace</b> was a <b>Regular</b> '
            'employee. Email <font color="blue"><u>hr@example.com</u></font>, '
            '<i>thanks</i> <strong>and</strong> <em>bye</em>')
    lines = richtext.layout(html, BASE, 10000)
    assert _texts(lines) == [
        "This is to certify that Ms. Ada B. Lovelace was a Regular employee. "
        "Email hr@example.com, thanks and bye"]
    assert _fmt_of(lines, "Lovelace").bold and not _fmt_of(lines, "certify").bold
    email = _fmt_of(lines, "hr@example.com")
    assert email.color == "blue" and email.underline and not email.bold
    assert _fmt_of(lines, "thanks").italic and _fmt_of(lines, "and").bold
    assert _fmt_of(lines, "bye").italic
    assert _fmt_of(lines, "employee.") == BASE


def test_unknown_tags_are_dropped_and_style_content_skipped():
    html = ('<string><style>.x { line-height: 2 }</style><blink>kept</blink> '
            '<span style="color: rgb(255,0,0); font-weight: bold">red</span></string>')
    lines = richtext.layout(html, BASE, 10000)
    assert _texts(lines) == ["kept red"]
    red = _fmt_of(lines, "red")
    assert red.color == "#ff0000" and red.bold


def test_font_size_attribute_uses_the_html_size_map():
    lines = richtext.layout('<font size="1"><b>Branch:</b> Street 1<br>T: 123</font>', BASE, 10000)
    assert _texts(lines) == ["Branch: Street 1", "T: 123"]
    assert [line.size for line in lines] == [8.0, 8.0]
    assert _fmt_of(lines, "Branch:") == BASE._replace(size=8.0, bold=True)


def test_blocks_and_breaks():
    # </p><br><p>: one empty line between the paragraphs
    html = "<p>First para.</p><br><p>Second para.</p>"
    assert _texts(richtext.layout(html, BASE, 10000)) == ["First para.", "", "Second para."]
    # one-column table rows; a row starting with <br> leaves an empty line
    html = ('<table cellpadding="0"><tr><td align="left">Row one.</td></tr>'
            '<tr><td align="left" style="padding: 0.08px 0;"><br>Row two.</td></tr></table>')
    assert _texts(richtext.layout(html, BASE, 10000)) == ["Row one.", "", "Row two."]
    # a trailing <br> adds no empty last line; text after it starts a new one
    assert _texts(richtext.layout("a<br>", BASE, 10000)) == ["a"]
    assert _texts(richtext.layout("a<br/>b", BASE, 10000)) == ["a", "b"]


def test_whitespace_collapses_and_nbsp_holds():
    lines = richtext.layout("  two   spaces\n\tand&nbsp;nbsp  ", BASE, 10000)
    assert _texts(lines) == ["two spaces and\xa0nbsp"]


def test_alignment_from_block_attributes():
    lines = richtext.layout('<p align="center">mid</p><div style="text-align: right">end</div>x',
                            BASE, 10000, "left")
    assert [(t, l.align) for t, l in zip(_texts(lines), lines)] == [
        ("mid", "center"), ("end", "right"), ("x", "left")]


def test_plain_text_wraps_exactly_like_a_plain_element():
    text = "This certification is being issued for whatever legal purpose it may serve."
    for width in (60, 150, 233.5, 400):
        lines = richtext.layout(text, BASE._replace(face="Arial"), width)
        assert _texts(lines) == wrap_text(text, "Helvetica", 11.0, width)


def test_wrapping_measures_each_run_in_its_own_font():
    html = "aaaa <b>mmmm mmmm</b>"
    plain_w = richtext.text_width("aaaa mmmm", BASE)
    bold_w = richtext.text_width("aaaa ", BASE) + richtext.text_width("mmmm", BASE._replace(bold=True))
    assert bold_w > plain_w
    # wide enough for the regular-weight string, too narrow for the bold one
    lines = richtext.layout(html, BASE, (plain_w + bold_w) / 2.0)
    assert _texts(lines)[0] == "aaaa"
    assert _texts(richtext.layout(html, BASE, bold_w + 0.01))[0] == "aaaa mmmm"


def test_a_word_split_across_runs_does_not_break_inside():
    # "<b>Manager</b>." is one word: it never breaks before the period
    html = "position of <b>Manager</b>."
    width = richtext.text_width("position of Manager", BASE) + 2.0
    assert _texts(richtext.layout(html, BASE, width)) == ["position of", "Manager."]


def test_overlong_word_is_hard_broken():
    lines = richtext.layout("<b>Supercalifragilistic</b>", BASE, 40)
    assert len(lines) > 1
    assert "".join(_texts(lines)) == "Supercalifragilistic"


# ── rendering ────────────────────────────────────────────────

def _make_prpt(parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _field(field, rich=True, y=0, h="20", dynamic=False, line_height=None):
    return (
        '<text-field field="%s"%s><element-style>'
        '<spatial-styles x="0" y="%s" min-width="300" min-height="%s"/>'
        '<text-styles font-face="Arial" font-size="11"%s/>%s'
        "</element-style></text-field>" % (
            field, ' rich-text-type="text/html"' if rich else "", y, h,
            ' line-height="%s"' % line_height if line_height else "",
            '<content-styles dynamic-height="true"/>' if dynamic else ""))


def _report(body):
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Q"/></r>',
        "datasources/ds.xml": (
            "<sql-datasource><query-definitions><query name=\"Q\"><static-query>"
            "SELECT * FROM t</static-query></query></query-definitions></sql-datasource>"),
        "layout.xml": ("<r><report-header><root-level-content>%s</root-level-content>"
                       "</report-header></r>" % body),
    })


ROW = {
    "line1": 'This is to certify that <b>Ms. Ada Lovelace</b> works here.',
    "email": 'Direct all emails to <font color="blue"><u>hr@example.com</u></font>.',
    "raw": "<b>not rich</b>",
}


def _pdf(prpt, row=ROW):
    return NativeRenderer(lambda sql, params: [row]).render(prpt, {})


def test_html_text_field_renders_styled_text_without_tags():
    pdf = _pdf(_report(_field("line1") + _field("email", y=30) + _field("raw", rich=False, y=60)))
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
    assert "Ms. Ada Lovelace" in text and "hr@example.com" in text
    assert "<b>" not in text.replace("<b>not rich</b>", "")
    assert "<font" not in text and "<u>" not in text
    # a text-field without rich-text-type keeps printing its value as is
    assert "<b>not rich</b>" in text
    assert b"/Helvetica-Bold" in pdf
    content = PdfReader(io.BytesIO(pdf)).pages[0].get_contents().get_data()
    assert b"0 0 1 rg" in content  # blue


def test_html_label():
    label = ('<label rich-text-type="text/html"><element-style>'
             '<spatial-styles x="0" y="0" min-width="300" min-height="12"/></element-style>'
             '<value>Email &lt;font color="blue"&gt;&lt;u&gt;x@y.z&lt;/u&gt;&lt;/font&gt;</value></label>')
    bundle = PrptBundle.from_bytes(_report(label))
    assert bundle.report_header.elements[0].rich_text == "text/html"
    pdf = _pdf(_report(label))
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "x@y.z" in text and "<font" not in text


def _painter():
    return Painter(rl_canvas.Canvas(io.BytesIO(), pagesize=(612, 792)), 792)


def test_dynamic_html_field_grows_by_its_laid_out_lines():
    row = {"line1": "<p>One.</p><br><p>Two.</p><font size=\"1\">small</font>"}
    band = PrptBundle.from_bytes(_report(_field("line1", h="0", dynamic=True))).report_header
    # 12 + 12 (empty line) + 12 + 8 (the size-1 line): HTML text is set at
    # 12pt whatever the element's font-size, as the Java server does
    assert _band_height(band, _painter(), row) == 44.0


def test_line_height_sets_a_minimum_line_pitch():
    text = "word " * 40
    plain = PrptBundle.from_bytes(_report(_field("t", rich=False, h="0", dynamic=True))).report_header
    tall = PrptBundle.from_bytes(_report(_field("t", rich=False, h="0", dynamic=True,
                                                line_height=20))).report_header
    lines = len(wrap_text(text.strip(), "Helvetica", 11.0, 300))
    assert lines > 1
    assert _band_height(plain, _painter(), {"t": text.strip()}) == lines * 11.0
    assert _band_height(tall, _painter(), {"t": text.strip()}) == lines * 20.0
    rich = PrptBundle.from_bytes(_report(_field("t", h="0", dynamic=True,
                                                line_height=20))).report_header
    assert _band_height(rich, _painter(), {"t": text.strip()}) == lines * 20.0
    # smaller than the font: no effect
    small = PrptBundle.from_bytes(_report(_field("t", rich=False, h="0", dynamic=True,
                                                 line_height=5))).report_header
    assert _band_height(small, _painter(), {"t": text.strip()}) == lines * 11.0


def test_line_height_is_inherited_from_the_band():
    body = ('<band><element-style><spatial-styles x="0" y="0" min-width="300" min-height="0"/>'
            '<text-styles line-height="20"/></element-style>%s</band>'
            % _field("t", rich=False, h="0", dynamic=True))
    band = PrptBundle.from_bytes(_report(body)).report_header
    assert band.elements[0].elements[0].style.line_height == 20.0
    assert _band_height(band, _painter(), {"t": "one line"}) == 20.0


def test_table_cell_padding_in_px_pads_every_line_like_java():
    # twg's COE without compensation builds its body as a one-column table,
    # each cell style="padding: 0.08px 0;". Probed on the Java server: every
    # line in such a cell (wrapped or an empty <br> line) gets the padding
    # above and below, a px counting as 72pt (0.08px → 5.76pt; 1px → 72pt);
    # padding:0 and a cell without style keep plain 12pt lines
    html = ('<table cellpadding="0" cellspacing="0" width="100%">'
            '<tr><td align="left" style="padding: 0.08px 0;">One two.</td></tr>'
            '<tr><td align="left" style="padding: 0.06px 0;"><br>Three.</td></tr>'
            '<tr><td>Plain.</td></tr></table>')
    lines = richtext.layout(html, BASE, 10000)
    assert _texts(lines) == ["One two.", "", "Three.", "Plain."]
    pads = [(round(l.pad_top, 2), round(l.pad_bottom, 2)) for l in lines]
    assert pads == [(5.76, 5.76), (4.32, 4.32), (4.32, 4.32), (0.0, 0.0)]
    # padding-top alone pads the top only; padding outside a cell does not
    assert [l.pad_top for l in richtext.layout(
        '<table><tr><td style="padding-top: 0.08px;">x</td></tr></table>', BASE, 10000)] == [
        richtext.PX_POINTS * 0.08]
    assert richtext.layout('<p style="padding: 0.08px 0;">x</p>', BASE, 10000)[0].pad_top == 0.0


def test_padded_cell_lines_measure_and_paint_at_the_java_pitch():
    row = {"line1": ('<table cellpadding="0" cellspacing="0" width="100%">'
                     '<tr><td style="padding: 0.08px 0;">One.</td></tr>'
                     '<tr><td style="padding: 0.08px 0;">Two.</td></tr></table>')}
    band = PrptBundle.from_bytes(_report(_field("line1", h="0", dynamic=True))).report_header
    # two 12pt lines, each 5.76pt above and below (Java: pitch 23.52pt)
    assert abs(_band_height(band, _painter(), row) - 2 * 23.52) < 0.01


def test_rich_text_line_height_adds_its_space_below_the_text():
    # twg's clearance letters: HTML fields with line-height="20". Java sets
    # each line's text at the top of its 20pt line (the extra space below);
    # native centred it, 4pt lower on every line. Plain text keeps centring
    # (the PHIC labels with line-height 15 match Java as they are).
    from test_subreport_params_and_row_height import _text_positions
    row = {"a": "First line.", "b": "First line."}
    body = _field("a", y=0, h="0", dynamic=True, line_height=20) + _field("b", y=100, h="0", dynamic=True)
    texts = _text_positions(NativeRenderer(lambda sql, p: [row]).render(_report(body), {}))
    (y_with, y_without) = [y for _p, t, y in texts if t == "First line."]
    # same baseline relative to each field's top (PDF y grows upward)
    assert abs((y_with - y_without) - 100.0) < 0.01
