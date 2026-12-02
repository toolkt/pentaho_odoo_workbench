"""Alignment inherited from the band, and a percentage y.

Shapes from a v19 client's (twg) reports, compared with the Java server:

* BIR invoice details, delivery receipts, payslip: the band sets
  common-styles vertical-alignment="middle" (and alignment="center"), each
  cell only its own horizontal alignment. Java centres the 10pt text in the
  18pt cells (alignment and vertical-alignment are inherited style keys); the
  native engine drew it at the top, ~5pt higher than Java.
* PHIC letter (SAR): the page header's logo has y="10%" in a band with no
  height of its own. Java places it at 0 (10% of nothing); the native engine
  read 10pt and pushed the whole page 10pt down.
"""
import io
import zipfile

from reportlab.pdfgen import canvas as rl_canvas

from native.bundle import PrptBundle
from native.painter import Painter
from native.renderer import _band_height


def _bundle(page_header="", details=""):
    parts = {
        "styles.xml": "<r><page-header>%s</page-header></r>" % page_header,
        "datadefinition.xml": "<r/>",
        "layout.xml": ("<r><group><data-body><details><root-level-content>%s"
                       "</root-level-content></details></data-body></group></r>" % details),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    return PrptBundle.from_bytes(buf.getvalue())


def _cell(extra="", field="qty"):
    return ('<text-field field="%s"><element-style>%s'
            '<spatial-styles x="0" y="0" min-width="30" min-height="18"/></element-style>'
            '</text-field>' % (field, extra))


BAND = ('<element-style><common-styles alignment="center" vertical-alignment="middle"/>'
        '</element-style>')


def test_cells_inherit_band_vertical_alignment():
    b = _bundle(details=BAND + _cell('<common-styles alignment="right"/>'))
    cell = b.group.details.elements[0]
    assert cell.style.valign == "middle"
    assert cell.style.align == "right"  # its own alignment wins


def test_cells_inherit_band_alignment():
    b = _bundle(details=BAND + _cell())
    assert b.group.details.elements[0].style.align == "center"


def test_explicit_vertical_alignment_wins():
    b = _bundle(details=BAND + _cell('<common-styles vertical-alignment="top"/>'))
    assert b.group.details.elements[0].style.valign == "top"


LOGO = ('<content><element-style><spatial-styles x="13" y="10%%" min-width="400" '
        'min-height="90"/></element-style><value>%s</value></content>')


def test_percent_y_in_a_band_without_height_is_zero():
    b = _bundle(page_header='<label><element-style><spatial-styles x="0" y="10%" '
                            'min-width="100" min-height="90"/></element-style>'
                            '<value>logo</value></label>')
    el = b.page_header.elements[0]
    assert el.style.y == 0.0
    painter = Painter(rl_canvas.Canvas(io.BytesIO(), pagesize=(612, 792)), 792)
    assert _band_height(b.page_header, painter, {}) == 90.0


def test_percent_y_is_relative_to_the_band_height():
    b = _bundle(page_header='<band><element-style><spatial-styles x="0" y="0" min-width="500" '
                            'min-height="200"/></element-style>'
                            '<label><element-style><spatial-styles x="0" y="10%" '
                            'min-width="100" min-height="20"/></element-style>'
                            '<value>x</value></label></band>')
    assert b.page_header.elements[0].elements[0].style.y == 20.0


def test_subreport_inherits_from_the_band_that_holds_it():
    # twg's payslip: the band holding the attendance sub-report sets
    # vertical-alignment="middle"; Java centres the sub-report's 8pt fields in
    # their 20pt boxes (inheritance crosses into the sub-report)
    master_band = ('<band><element-style><common-styles vertical-alignment="middle"/>'
                   '<text-styles font-face="Arial"/></element-style>'
                   '<sub-report href="/subreport/content.xml"/></band>')
    parts = {
        "styles.xml": "<r/>", "datadefinition.xml": "<r/>",
        "layout.xml": ("<r><report-header><root-level-content>%s</root-level-content>"
                       "</report-header></r>" % master_band),
        "subreport/styles.xml": "<r/>", "subreport/datadefinition.xml": "<r/>",
        "subreport/layout.xml": ("<r><report-header><root-level-content>%s%s"
                                 "</root-level-content></report-header></r>"
                                 % (_cell(field="overtime"),
                                    _cell('<common-styles vertical-alignment="top"/>', "own"))),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    sub = PrptBundle.from_bytes(buf.getvalue()).report_header.elements[0].elements[0].subreport
    inherited, own = sub.report_header.elements
    assert inherited.style.valign == "middle"
    assert inherited.style.font_face == "Arial"
    assert own.style.valign == "top"
