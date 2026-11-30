"""html-export attributes and <content> resource values.

Both shapes come from a v19 client's (twg) certificate reports, rebuilt here
as synthetic bundles:

* Report Designer writes the html-export attribute ``extra-raw-content`` as
  a child element (``<html:extra-raw-content>&lt;style&gt;…``) of bands and
  text-fields, next to an ``attribute-expression`` targeting the same
  attribute. PDF output ignores both.
* A ``resource-type="resource-key"`` value carries a triple-quoted
  design-time suffix naming the designer's original file; the bundle path is
  the field after the loader class. A ``resource-type="local-ref"`` value is
  a designer's absolute path that exists on no server: Java draws nothing.
"""
import io
import zipfile

import pytest
from pypdf import PdfReader

from native.bundle import PrptBundle
from native.model import UnsupportedFeature
from native.renderer import NativeRenderer

HTML_NS = "http://reporting.pentaho.org/namespaces/engine/attributes/html"
CORE_NS = "http://reporting.pentaho.org/namespaces/engine/attributes/core"
LOADER = "org.pentaho.reporting.libraries.docbundle.bundleloader.RepositoryResourceBundleLoader"


def _make_prpt(parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for path, content in parts.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _report(layout_body, extra_parts=None):
    parts = {
        "styles.xml": "<r/>",
        "datadefinition.xml": '<r><data-source report-query="Q"/></r>',
        "datasources/ds.xml": (
            "<sql-datasource><query-definitions><query name=\"Q\"><static-query>"
            "SELECT name FROM t</static-query></query></query-definitions></sql-datasource>"),
        "layout.xml": (
            '<layout xmlns:html="%s" xmlns:core="%s"><report-header><root-level-content>%s'
            "</root-level-content></report-header></layout>" % (HTML_NS, CORE_NS, layout_body)),
    }
    parts.update(extra_parts or {})
    return _make_prpt(parts)


def _pdf_text(data):
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)


# ── gap 3: html:extra-raw-content ────────────────────────────

EXTRA_RAW = "<html:extra-raw-content>&lt;style&gt;body { line-height: 2.0; }&lt;/style&gt;</html:extra-raw-content>"
EXPR = ('<attribute-expression namespace="%s" name="extra-raw-content" '
        'formula="=&quot;&lt;style&gt;&lt;/style&gt;&quot;"/>' % HTML_NS)


def test_html_extra_raw_content_children_are_ignored_everywhere():
    prpt = _report(
        EXTRA_RAW  # directly under root-level-content
        + "<band><element-style><spatial-styles x=\"0\" y=\"0\" min-width=\"300\" min-height=\"20\"/>"
          "</element-style>" + EXPR
        + '<text-field core:field="name"><element-style>'
          '<spatial-styles x="0" y="0" min-width="300" min-height="12"/></element-style>'
        + EXTRA_RAW + EXPR + "</text-field></band>")
    bundle = PrptBundle.from_bytes(prpt)
    band = bundle.report_header.elements
    assert [e.kind for e in band] == ["band"]
    assert [e.kind for e in band[0].elements] == ["text-field"]

    pdf = NativeRenderer(lambda sql, params: [{"name": "Ada"}]).render(prpt, {})
    text = _pdf_text(pdf)
    assert "Ada" in text
    assert "line-height" not in text and "style" not in text


def test_unknown_non_html_child_element_still_raises():
    # only the html-export namespace is skipped; a genuinely unknown element
    # keeps failing loudly
    prpt = _report('<band><mystery-element/></band>')
    with pytest.raises(UnsupportedFeature):
        PrptBundle.from_bytes(prpt)
