"""band-styles layout="row" and layout="block".

Shapes from a v19 client's (twg) statement of account and certificates,
rebuilt as synthetic bundles:

* SOA details: a band with layout="row", no height of its own
  (min-height="100%"), whose text cells all have min-height="100%" and
  arbitrary, even overlapping, x/y. Java places the cells left to right by
  their widths and makes the row as tall as its tallest cell's content; the
  "100%" cells then fill that height. The native engine used to give each
  row height 0, so the rows stacked into one black block.
* SOA column captions: a row band whose labels carry stray y values (180)
  that the row layout ignores.
* Certificates: a band with layout="block" stacks its children top to bottom
  in document order at the band's width, x/y ignored, invisible children
  taking no space (the compensation table's rows, the letter's paragraphs).
"""
import io
import zipfile

from reportlab.pdfgen import canvas as rl_canvas

from native.bundle import PrptBundle
from native.painter import Painter, wrap_text
from native.renderer import NativeRenderer, _band_height, _paint_band


def _make_prpt(parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _style(x=0, y=0, w=100, h="12", layout=None, extra=""):
    return ("<element-style>%s<spatial-styles x=\"%s\" y=\"%s\" min-width=\"%s\" min-height=\"%s\"/>"
            "%s</element-style>" % ('<band-styles layout="%s"/>' % layout if layout else "",
                                    x, y, w, h, extra))


PAD = '<border-styles padding-top="2" padding-bottom="2" border-bottom-width="0.5" border-bottom-style="solid"/>'
FONT = '<text-styles font-face="Arial" font-size="8"/>'


def _cell(field, x, y, w, h="100%"):
    return '<text-field field="%s">%s</text-field>' % (field, _style(x, y, w, h, extra=PAD + FONT))


def _label(text, x, y, w, h="12", extra=FONT):
    return "<label>%s<value>%s</value></label>" % (_style(x, y, w, h, extra=extra), text)


def _report(details="", header=""):
    return _make_prpt({
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Q"/></r>',
        "datasources/ds.xml": (
            "<sql-datasource><query-definitions><query name=\"Q\"><static-query>"
            "SELECT * FROM t</static-query></query></query-definitions></sql-datasource>"),
        "layout.xml": (
            "<r><report-header><root-level-content>%s</root-level-content></report-header>"
            "<group><data-body><details><root-level-content>%s</root-level-content></details>"
            "</data-body></group></r>" % (header, details)),
    })


# the SOA details row: overlapping x (89.9 twice, 339.659 twice), stray y=1
SOA_ROW = (
    '<band>%s' % _style(0, 0, 527, "100%", layout="row")
    + _cell("date", 0, 1, 48.5) + _cell("ref", 89.9, 0, 55) + _cell("branch", 89.9, 0, 37)
    + _cell("notes", 339.659, 0, 30)
    + "</band>")


class _Recorder(Painter):
    """A painter that records where text and borders go."""

    def __init__(self):
        Painter.__init__(self, rl_canvas.Canvas(io.BytesIO(), pagesize=(612, 792)), 792)
        self.texts = []
        self.border_boxes = []

    def draw_text(self, box, text, style):
        self.texts.append((text, box))
        Painter.draw_text(self, box, text, style)

    def draw_borders(self, box, style):
        if style.borders:
            self.border_boxes.append(box)
        Painter.draw_borders(self, box, style)


def _details(prpt):
    return PrptBundle.from_bytes(prpt).group.details


ROW = {"date": "11/30/2026", "ref": "SI-1", "branch": "Main", "notes": "short"}


def test_row_band_is_as_tall_as_its_tallest_cell():
    details = _details(_report(SOA_ROW))
    painter = _Recorder()
    one_line = 8 + 2 + 2 + 0.5  # font size + padding + bottom border
    assert _band_height(details, painter, ROW) == one_line
    # "notes" is 30pt wide: it wraps to three lines and the whole row grows
    tall = dict(ROW, notes="wraps onto several lines")
    # the 30pt notes cell has no side padding
    lines = len(wrap_text("wraps onto several lines", "Helvetica", 8, 30))
    assert lines > 1
    assert _band_height(details, painter, tall) == lines * 8 + 2 + 2 + 0.5


def test_row_cells_sit_left_to_right_by_width_and_fill_the_row():
    details = _details(_report(SOA_ROW))
    painter = _Recorder()
    tall = dict(ROW, notes="wraps onto several lines")
    height = _paint_band(details, painter, 10.0, 100.0, tall, avail_w=527)
    boxes = dict(painter.texts)
    # x ignored: each cell starts where the previous one ends
    assert [round(boxes[t][0], 3) for t in ("11/30/2026", "SI-1", "Main")] == [10.0, 58.5, 113.5]
    assert round(boxes["wraps onto several lines"][0], 3) == 150.5
    # y ignored (date has y=1) and every 100% cell is as tall as the row
    for text, (x, y, w, h) in painter.texts:
        assert y == 100.0
        assert h == height
    assert [round(b[2], 3) for b in painter.border_boxes] == [48.5, 55.0, 37.0, 30.0]


def test_row_details_do_not_overlap(monkeypatch):
    prpt = _report(SOA_ROW)
    rows = [dict(ROW, ref="SI-%d" % i) for i in range(3)]
    calls = []
    original = Painter.draw_text

    def spy(self, box, text, style):
        calls.append((text, box))
        return original(self, box, text, style)

    monkeypatch.setattr(Painter, "draw_text", spy)
    NativeRenderer(lambda sql, params: rows).render(prpt, {})
    ys = [box[1] for text, box in calls if text.startswith("SI-")]
    assert len(ys) == 3
    assert ys[1] - ys[0] == ys[2] - ys[1] == 8 + 2 + 2 + 0.5


def test_row_layout_ignores_stray_child_y():
    # SOA column captions: labels at y=180 inside a 9.5pt row band at y=272.5
    header = ('<band>%s' % _style(0, 272.5, 100, "9.5", layout="row")
              + _label("Invoice Date", 0, 180, 48, "20") + _label("Due Date", 59, 0, 48.5, "20")
              + "</band>")
    band = PrptBundle.from_bytes(_report(header=header)).report_header
    painter = _Recorder()
    assert _band_height(band, painter, {}) == 272.5 + 20
    _paint_band(band, painter, 0.0, 0.0, {})
    boxes = dict(painter.texts)
    assert boxes["Invoice Date"][:2] == (0.0, 272.5)
    assert boxes["Due Date"][:2] == (48.0, 272.5)


def test_root_level_row_band():
    # layout="row" on the root-level-content itself
    details = ('<element-style><band-styles layout="row"/></element-style>'
               + _cell("date", 50, 5, 40) + _cell("ref", 0, 0, 60))
    band = _details(_report(details))
    painter = _Recorder()
    _paint_band(band, painter, 0.0, 0.0, ROW, avail_w=500)
    boxes = dict(painter.texts)
    assert boxes["11/30/2026"][:2] == (0.0, 0.0)
    assert boxes["SI-1"][:2] == (40.0, 0.0)


BLOCK = (
    '<band>%s' % _style(63, 231.5, 456, "20", layout="block")
    # stray x/y and out-of-order y values: block layout ignores them
    + _label("first", 0, 234, 400, "0", extra=FONT + '<content-styles dynamic-height="true"/>')
    + '<band>%s</band>' % _style(0, 0, 100, "20")
    + _label("second", 79, 10, 400, "0", extra=FONT + '<content-styles dynamic-height="true"/>')
    + '<band><element-style><common-styles visible="false"/>'
      '<spatial-styles min-width="100" min-height="50"/></element-style></band>'
    + _label("third", 0, 0, 120, "20")
    + "</band>")


def test_block_band_stacks_children_in_order():
    band = PrptBundle.from_bytes(_report(header=BLOCK)).report_header
    painter = _Recorder()
    # 8 (first) + 20 (spacer) + 8 (second) + 0 (invisible) + 20 (third)
    assert _band_height(band, painter, {}) == 231.5 + 56
    _paint_band(band, painter, 0.0, 0.0, {})
    boxes = dict(painter.texts)
    assert boxes["first"][:3] == (63.0, 231.5, 456.0)
    assert boxes["second"][:3] == (63.0, 231.5 + 28, 456.0)
    assert boxes["third"][:3] == (63.0, 231.5 + 36, 456.0)


def test_block_rows_of_canvas_bands_with_visibility_formula():
    # the compensation table: a block band of canvas rows, a row hidden by a
    # style-expression when its amount is 0
    def table_row(field, label):
        return ('<band><element-style><spatial-styles min-width="100" min-height="20"/></element-style>'
                '<style-expression style-key="visible" formula="=IF([%s]=0;&quot;false&quot;;&quot;true&quot;)"/>'
                '%s%s</band>' % (field, _label(label, 40, 0, 120, "20"),
                                 '<number-field field="%s" format="#,##0.00">%s</number-field>'
                                 % (field, _style(160, 0, 120, "20", extra=FONT))))
    block = ('<band>%s' % _style(72, 0, 360, "0", layout="block")
             + table_row("wage", "Basic Salary") + table_row("others", "Others")
             + table_row("total", "TOTAL GROSS") + "</band>")
    band = PrptBundle.from_bytes(_report(header=block)).report_header
    painter = _Recorder()
    data = {"wage": 25000, "others": 0, "total": 25000}
    assert _band_height(band, painter, data) == 40
    _paint_band(band, painter, 0.0, 0.0, data)
    boxes = dict(painter.texts)
    assert "Others" not in boxes
    assert boxes["Basic Salary"][:2] == (112.0, 0.0)
    assert boxes["TOTAL GROSS"][:2] == (112.0, 20.0)
    assert boxes["25,000.00"][0] == 232.0


def test_canvas_band_keeps_positions():
    # no layout (canvas): x/y are honored and the band is as tall as its
    # lowest child — unchanged by the row/block support
    canvas = ('<band>%s' % _style(10, 5, 300, "0")
              + _label("a", 100, 30, 50) + _label("b", 0, 0, 50) + "</band>")
    band = PrptBundle.from_bytes(_report(header=canvas)).report_header
    painter = _Recorder()
    assert _band_height(band, painter, {}) == 5 + 30 + 12
    _paint_band(band, painter, 0.0, 0.0, {})
    boxes = dict(painter.texts)
    assert boxes["a"][:2] == (110.0, 35.0)
    assert boxes["b"][:2] == (10.0, 5.0)
