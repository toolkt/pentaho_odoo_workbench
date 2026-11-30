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
import logging
import struct
import zipfile
import zlib

import pytest
from pypdf import PdfReader

from native.bundle import PrptBundle, _resource_key_path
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


def _png(width=4, height=2):
    """A tiny valid RGB PNG."""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    raw = b"".join(b"\x00" + b"\x00\x00\xff" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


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


# ── gap 4: resource keys with a design-time suffix ────────────

DESIGNTIME_KEY = (
    'resourcekey:%s;resources/image.png;"""l:designtime::original_value='
    '/Users/someone/Downloads/[Shared] _ LETTERHEAD_page-0001.jpg"""' % LOADER)


def test_resource_key_path_ignores_designtime_metadata():
    assert _resource_key_path(DESIGNTIME_KEY) == "resources/image.png"
    # metadata with a ';' inside its quotes does not shift the fields
    assert _resource_key_path(
        'resourcekey:%s;resources/a.png;"""l:x=/Users/a;b.png"""' % LOADER) == "resources/a.png"
    assert _resource_key_path("resourcekey:%s;resources/b.jpeg" % LOADER) == "resources/b.jpeg"
    assert _resource_key_path("resourcekey:%s" % LOADER) is None


def _content(value, resource_type):
    return ('<content><element-style><spatial-styles x="0" y="0" min-width="40" min-height="20"/>'
            '</element-style><core:value resource-type="%s">%s</core:value></content>'
            % (resource_type, value.replace("&", "&amp;").replace('"', "&quot;")
               .replace("<", "&lt;")))


def test_resource_key_with_designtime_suffix_loads_bundle_image():
    png = _png()
    prpt = _report(_content(DESIGNTIME_KEY, "resource-key"), {"resources/image.png": png})
    content = PrptBundle.from_bytes(prpt).report_header.elements[0]
    assert content.resource == png
    pdf = NativeRenderer(lambda sql, params: []).render(prpt, {})
    assert b"/Subtype /Image" in pdf


def test_local_ref_to_a_designer_path_draws_nothing(caplog):
    # Java resolves a local-ref on the report server's filesystem; a
    # designer's /Users/… path is not there, so the element stays empty and
    # the rest of the report renders
    prpt = _report(_content("/Users/someone/Downloads/letterhead.jpg", "local-ref")
                   + '<label><element-style><spatial-styles x="0" y="30" min-width="200" '
                     'min-height="12"/></element-style><core:value>Body text</core:value></label>')
    with caplog.at_level(logging.WARNING):
        bundle = PrptBundle.from_bytes(prpt)
    assert bundle.report_header.elements[0].resource is None
    assert "letterhead.jpg" in caplog.text
    pdf = NativeRenderer(lambda sql, params: []).render(prpt, {})
    assert "Body text" in _pdf_text(pdf)
    assert b"/Subtype /Image" not in pdf


def test_relative_local_ref_naming_a_bundle_entry_is_read():
    png = _png()
    prpt = _report(_content("resources/logo.png", "local-ref"), {"resources/logo.png": png})
    assert PrptBundle.from_bytes(prpt).report_header.elements[0].resource == png


def test_resource_key_to_a_missing_part_still_raises():
    prpt = _report(_content(DESIGNTIME_KEY, "resource-key"))
    with pytest.raises(UnsupportedFeature):
        PrptBundle.from_bytes(prpt)
