"""Text colour: style `color` (Report Designer writes it in content-styles).

twg's payslip: white bold captions ("Earnings", "Amount") on a band with
background-color="#050101"; the native engine painted every text black, so the
captions vanished into the black bar.
"""
import io
import zipfile

from pypdf import PdfReader

from native.bundle import PrptBundle
from native.renderer import NativeRenderer


def _report(band_color="", label_color='<content-styles color="white"/>'):
    band = ('<band><element-style><border-styles background-color="#050101"/>%s'
            '<spatial-styles x="0" y="0" min-width="224" min-height="15"/></element-style>'
            '<label><element-style>%s<spatial-styles x="0" y="2" min-width="140" min-height="10"/>'
            '<text-styles font-face="Arial" bold="true" font-size="9"/></element-style>'
            '<value>Earnings</value></label></band>' % (band_color, label_color))
    parts = {"styles.xml": "<r/>", "datadefinition.xml": "<r/>",
             "layout.xml": "<r><report-header><root-level-content>%s</root-level-content>"
                           "</report-header></r>" % band}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _label(prpt):
    return PrptBundle.from_bytes(prpt).report_header.elements[0].elements[0]


def _stream(prpt):
    out = NativeRenderer(lambda s, p: []).render(prpt, {"ids": []})
    return PdfReader(io.BytesIO(out)).pages[0].get_contents().get_data()


def test_content_styles_color_is_parsed():
    assert _label(_report()).style.color == "white"


def test_text_is_painted_in_its_color():
    stream = _stream(_report())
    assert b"1 1 1 rg" in stream
    assert b"Earnings" in stream


def test_color_is_inherited_from_the_band():
    prpt = _report(band_color='<content-styles color="#ff0000"/>', label_color="")
    assert _label(prpt).style.color == "#ff0000"
    assert b"1 0 0 rg" in _stream(prpt)


def test_default_text_is_black():
    prpt = _report(label_color="")
    assert _label(prpt).style.color is None
    assert b"0 0 0 rg" in _stream(prpt)
