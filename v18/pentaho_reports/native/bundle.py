"""Parse a .prpt bundle (zip of XML) into the native model.

Only the feature subset used by the Piaggio reports is understood; anything
else raises UnsupportedFeature so callers can surface a clear error.
"""
import csv
import io
import logging
import zipfile
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

from .model import (
    Band,
    BorderSide,
    Element,
    Group,
    NamedExpression,
    PageDef,
    PlainParameter,
    Style,
    UnsupportedFeature,
)

_logger = logging.getLogger(__name__)

ELEMENT_KINDS = {
    "label",
    "text-field",
    "number-field",
    "date-field",
    "content",
    "content-field",
    "band",
    "horizontal-line",
    "vertical-line",
    "rectangle",
    "sub-report",
    "simple-barcodes",
    "simple-barcode",  # rare singular spelling seen in a few real bundles
}

# structural / non-element children that may appear inside band content.
# input-/output-parameter children of a <sub-report> element are skipped:
# the parameter mapping the engine honors is the sub-report's own
# datadefinition.xml <parameter-mapping>. "element-style" is NOT listed here
# — every call site that can see it (_parse_band_content, _parse_element)
# handles it explicitly before consulting this set, so including it here
# would be dead code.
_IGNORED_CHILDREN = {"input-parameter", "output-parameter"}


# Attributes in this namespace (html:extra-raw-content, html:class, ...) only
# feed Pentaho's HTML export. Report Designer writes multi-line ones as child
# elements (<html:extra-raw-content>&lt;style&gt;…</html:extra-raw-content>)
# next to an element's real children; for PDF output they mean nothing.
HTML_ATTRIBUTES_NS = "http://reporting.pentaho.org/namespaces/engine/attributes/html"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _is_html_attribute(tag: str) -> bool:
    """True for an html-export attribute written as a child element."""
    return tag.startswith("{%s}" % HTML_ATTRIBUTES_NS)


def _is_ignorable_child(name: str) -> bool:
    """True for structural children we deliberately do not model.

    This includes Pentaho's dynamic conditional-formatting expressions
    (``style-expression``, ``attribute-expression``, and any future
    ``*-expression``) which compute style/attribute values at report-run
    time from formulas. Those the renderer evaluates are picked out before
    this check (``style-expression``; a core ``value``/``field``
    ``attribute-expression``); the rest are skipped and the element keeps its
    static look — a known fidelity limitation.
    """
    return name in _IGNORED_CHILDREN or name.endswith("-expression")


CORE_ATTRIBUTES_NS = "http://reporting.pentaho.org/namespaces/engine/attributes/core"
# the core attributes whose formula the renderer evaluates per row
_EVALUATED_ATTRIBUTES = ("value", "field")


def _is_core_value_expression(node) -> bool:
    """True for <attribute-expression namespace=core name=value|field formula=…>.

    Every other attribute-expression stays skipped (see _is_ignorable_child).
    """
    a = _attrs_by_local(node)
    return (a.get("namespace") == CORE_ATTRIBUTES_NS
            and a.get("name") in _EVALUATED_ATTRIBUTES and bool(a.get("formula")))


def _attrs_by_local(node) -> Dict[str, str]:
    return {_local(k): v for k, v in node.attrib.items()}


def _to_float(value: Optional[str], default: float = 0.0) -> float:
    if value in (None, ""):
        return default
    if value.endswith("%"):
        # Percent-of-parent spatial values (e.g. min-width="100%", a
        # right-edge x="20%") are not modeled as relative layout by this
        # renderer. Treat the numeric part as an absolute point value —
        # an approximation, but it never crashes and is exact for the
        # common "min-width=100%" (fill the band) case. min-height="%" is
        # handled separately as height_pct before reaching here.
        value = value[:-1]
    if not value:
        # a bare "%" (or otherwise empty after stripping the suffix) has no
        # numeric part to parse — fall back to the default rather than
        # raising ValueError from float("").
        return default
    return float(value)


def _resolve_percent_y(elements, parent_height: float) -> None:
    """y="10%" is 10% of the parent band's height: 0 in a band with no
    height of its own (Java; twg's PHIC letter logo)."""
    for el in elements:
        pct = el.style.__dict__.pop("y_pct", None)
        if pct is not None:
            el.style.y = (parent_height or 0.0) * pct / 100.0


def _resource_key_path(value: str) -> Optional[str]:
    """Bundle path of a serialized 'resourcekey:<loader>;<path>;<metadata>'.

    The serialization is CSV with ';' separators and '"' quoting, so the
    metadata field arrives wrapped in three double quotes (a quoted field
    whose own value starts and ends with one) and may itself contain ';'; a
    path that needed quoting would be quoted the same way.
    """
    body = value[len("resourcekey:"):]
    try:
        fields = next(csv.reader([body], delimiter=";", quotechar='"'))
    except (csv.Error, StopIteration):
        return None
    if len(fields) < 2:
        return None
    return fields[1].strip() or None


class PrptBundle:
    def __init__(self):
        self.page = PageDef()
        self.watermark = Band()
        self.page_header = Band()
        self.page_footer = Band()
        self.report_header = Band()
        self.report_footer = Band()
        self.root_style = Style()  # layout.xml root element-style (sub-report placement)
        self.group = Group()
        self.query_name = None   # type: Optional[str]
        self.sql = None          # type: Optional[str]
        self.parameters = {}     # type: Dict[str, PlainParameter]
        # sub-report <input-parameter name alias>: master value → own parameter
        self.input_mappings = []  # type: List[Tuple[str, str]]
        # datadefinition.xml <expression>s, in document order
        self.expressions = []  # type: List[NamedExpression]

    # ── construction ────────────────────────────────────────

    @classmethod
    def from_bytes(cls, data: bytes) -> "PrptBundle":
        zf = zipfile.ZipFile(io.BytesIO(data))
        return cls._from_zip(zf, prefix="")

    @classmethod
    def _from_zip(cls, zf: zipfile.ZipFile, prefix: str) -> "PrptBundle":
        bundle = cls()
        bundle._zf = zf
        bundle._prefix = prefix
        bundle._parse_styles(ET.fromstring(zf.read(prefix + "styles.xml")))
        bundle._parse_layout(ET.fromstring(zf.read(prefix + "layout.xml")))
        bundle._parse_datadefinition(ET.fromstring(zf.read(prefix + "datadefinition.xml")))
        bundle._inherit_text_styles()
        return bundle

    def _inherit_text_styles(self, parent: Optional[Style] = None) -> None:
        """Pass text styles down report root → band → nested band → element.

        An element inherits every font property it does not set itself, as
        in the Java engine (e.g. an <details-footer> band's font-face="Arial"
        applies to its labels). Inheritance crosses into a sub-report: its
        root inherits from the sub-report element (`parent`), as Java does
        (twg's payslip: the holding band's vertical-alignment="middle").
        """
        def inherit(style: Style, parent: Style) -> None:
            explicit = getattr(style, "explicit_text", ())
            for key in Style.INHERITED_TEXT:
                if key not in explicit:
                    setattr(style, key, getattr(parent, key))

        def walk(band_style: Style, elements, parent: Style) -> None:
            inherit(band_style, parent)
            for el in elements:
                inherit(el.style, band_style)
                if el.kind == "band":
                    walk(el.style, el.elements, band_style)
                elif el.kind == "sub-report" and el.subreport is not None:
                    el.subreport._inherit_text_styles(el.style)

        root = self.root_style
        if parent is not None:
            inherit(root, parent)
        bands = [self.watermark, self.page_header, self.page_footer,
                 self.report_header, self.report_footer]
        group = self.group
        while group is not None:
            bands.extend([group.header, group.footer, group.details, group.no_data,
                          group.details_header, group.details_footer])
            group = group.child
        for band in bands:
            walk(band.style, band.elements, root)

    # ── styles.xml: page setup + page bands ─────────────────

    def _parse_styles(self, root) -> None:
        for child in root:
            name = _local(child.tag)
            if name == "page-definition":
                a = _attrs_by_local(child)
                self.page = PageDef(
                    format=a.get("pageformat", "LETTER"),
                    orientation=a.get("orientation", "portrait"),
                    margins=(
                        _to_float(a.get("margin-top")),
                        _to_float(a.get("margin-left")),
                        _to_float(a.get("margin-bottom")),
                        _to_float(a.get("margin-right")),
                    ),
                    # custom page size (no pageformat attr), e.g. BIR 612x920
                    width=_to_float(a.get("width")),
                    height=_to_float(a.get("height")),
                )
            elif name == "watermark":
                self.watermark = self._parse_band_content(child)
            elif name == "page-header":
                self.page_header = self._parse_band_content(child)
            elif name == "page-footer":
                self.page_footer = self._parse_band_content(child)

    # ── layout.xml: report bands + group ────────────────────

    def _parse_layout(self, root) -> None:
        for child in root:
            name = _local(child.tag)
            if name == "report-header":
                self.report_header = self._root_level_band(child)
            elif name == "report-footer":
                self.report_footer = self._root_level_band(child)
            elif name == "group":
                self.group = self._parse_group(child)
            elif name == "element-style":
                self.root_style = self._parse_style(child)
            else:
                raise UnsupportedFeature("layout section %r" % name)

    def _parse_group(self, node) -> Group:
        group = Group()
        gf = _attrs_by_local(node).get("group-fields", "")
        group.fields = [f for f in gf.split(",") if f]
        for child in node:
            name = _local(child.tag)
            if name == "fields":
                declared = [f.text for f in child if _local(f.tag) == "field" and f.text]
                for f in declared:
                    if f not in group.fields:
                        group.fields.append(f)
            elif name == "group-header":
                group.header = self._root_level_band(child)
            elif name == "group-footer":
                group.footer = self._root_level_band(child)
            elif name == "data-body":
                for sub in child:
                    sname = _local(sub.tag)
                    if sname == "details":
                        group.details = self._root_level_band(sub)
                    elif sname == "no-data":
                        group.no_data = self._root_level_band(sub)
                    elif sname == "details-header":
                        group.details_header = self._section_band(sub)
                    elif sname == "details-footer":
                        group.details_footer = self._section_band(sub)
                    elif sname == "element-style":
                        continue
                    else:
                        raise UnsupportedFeature("data-body section %r" % sname)
            elif name == "group-body":
                # a group-body wraps exactly one nested <group> (multi-level
                # grouping, e.g. GL listings grouped by account then
                # sub-account) — recurse and attach it as this group's child.
                # This group itself stays a non-leaf: no details/no_data.
                #
                # Mirrors data-body's philosophy: a known-ignorable sibling
                # (element-style — seen on real group-body nodes) is skipped,
                # anything else unexpected raises. If no <group> child turns
                # up at all, this is a malformed/unsupported group-body —
                # previously this silently left group.child = None, which
                # downgrades the group to an empty leaf and silently drops
                # its data rows instead of surfacing a clear error.
                found_group = False
                for sub in child:
                    sname = _local(sub.tag)
                    if sname == "group":
                        group.child = self._parse_group(sub)
                        found_group = True
                    elif sname == "element-style":
                        continue
                    else:
                        raise UnsupportedFeature("group-body child %r" % sname)
                if not found_group:
                    raise UnsupportedFeature("group-body without a nested group")
            elif name == "element-style":
                continue
            else:
                raise UnsupportedFeature("group section %r" % name)
        return group

    def _root_level_band(self, node) -> Band:
        for child in node:
            if _local(child.tag) == "root-level-content":
                return self._with_section_subreports(node, self._parse_band_content(child))
        return Band()

    def _with_section_subreports(self, node, band: Band) -> Band:
        """The section's band, plus sub-reports written beside its root-level-content.

        Report Designer writes a sub-report placed in a section (not inside
        a band of it) as a sibling AFTER <root-level-content> (twg's
        receiving report: the line items). Java prints the band, then each
        such sub-report below it at the section's width: a block layout of
        the band and the sub-reports, in document order.
        """
        subreports = [self._parse_element(child) for child in node
                      if _local(child.tag) == "sub-report"]
        if not subreports:
            return band
        root = Element(kind="band", style=band.style, elements=band.elements)
        section = Band(elements=[root] + subreports)
        section.style.layout = "block"
        return section

    def _section_band(self, node) -> Band:
        """A band whose elements may sit directly in the section tag.

        Report Designer writes <details-header>/<details-footer> content
        straight under the section (no <root-level-content> wrapper, e.g.
        tk_purchase_order_form.prpt); accept the wrapped form too.
        """
        for child in node:
            if _local(child.tag) == "root-level-content":
                return self._with_section_subreports(node, self._parse_band_content(child))
        return self._parse_band_content(node)

    def _parse_band_content(self, node) -> Band:
        band = Band()
        for child in node:
            name = _local(child.tag)
            if name == "element-style":
                band.style = self._parse_style(child)
            elif _is_ignorable_child(name) or _is_html_attribute(child.tag):
                continue
            else:
                band.elements.append(self._parse_element(child))
        _resolve_percent_y(band.elements, band.style.height)
        return band

    # ── elements ────────────────────────────────────────────

    def _parse_element(self, node) -> Element:
        kind = _local(node.tag)
        if kind not in ELEMENT_KINDS:
            raise UnsupportedFeature("element %r" % kind)

        el = Element(kind=kind)
        a = _attrs_by_local(node)
        el.field = a.get("field")
        el.fmt = a.get("format") or a.get("format-string")
        el.null_value = a.get("null-value")
        el.rich_text = a.get("rich-text-type")
        if kind in ("simple-barcodes", "simple-barcode"):
            el.barcode_type = a.get("type")
        resource_type = None

        for child in node:
            cname = _local(child.tag)
            if cname == "element-style":
                el.style = self._parse_style(child)
            elif cname == "value":
                el.value = child.text or ""
                resource_type = _attrs_by_local(child).get("resource-type")
            elif cname == "style-expression":
                # per-row styling formula, e.g. border-top-style =
                # IF(ISBLANK([ceo]); "none"; "solid") — evaluated at render
                ea = _attrs_by_local(child)
                if ea.get("style-key") and ea.get("formula"):
                    el.style_expressions.append((ea["style-key"], ea["formula"]))
            elif cname == "attribute-expression" and _is_core_value_expression(child):
                # an element's printed value (or the column it binds) from a
                # formula, e.g. value = IF([tax]=[tax_name3];"Zero-Rated Sales";" ")
                ea = _attrs_by_local(child)
                el.attribute_expressions.append((ea["name"], ea["formula"]))
            elif _is_ignorable_child(cname) or _is_html_attribute(child.tag):
                # dynamic expressions / structural children we don't model —
                # see _is_ignorable_child — and html-export-only attributes
                # (an attribute-expression targeting one is an *-expression,
                # skipped the same way). Checked before the band-recursion
                # branch below so such a sibling of a band's child elements
                # is skipped rather than mis-parsed as one.
                continue
            elif kind == "band":
                el.elements.append(self._parse_element(child))
            else:
                raise UnsupportedFeature("%s child %r" % (kind, cname))

        if kind == "band":
            _resolve_percent_y(el.elements, el.style.height)
        if kind == "content":
            el.resource = self._load_resource(el.value, resource_type)
        if kind == "sub-report":
            href = a.get("href", "")
            # href "/subreport/content.xml" → nested bundle dir "subreport/".
            # Pentaho always expresses href relative to the OUTERMOST bundle
            # root, even inside a nested subreport's own layout.xml — e.g. a
            # subreport living at "subreport/" has its own nested sub-report
            # href as "/subreport/subreport/content.xml", not
            # "/subreport/content.xml" relative to itself. So this must NOT
            # be prefixed with self._prefix (doing so double-nests the path
            # and looks up a part that doesn't exist).
            sub_prefix = href.strip("/").rsplit("/", 1)[0] + "/"
            # Check the nested bundle's parts actually exist before recursing.
            # A small number of real-world bundles reference a nested
            # sub-report part that isn't actually present in the archive
            # (very deep nesting / a stale export); render without that
            # sub-report rather than failing the whole report — a known
            # fidelity limitation. This check is deliberately narrow (just a
            # namelist membership test) so it does NOT swallow an unrelated
            # KeyError raised deeper inside a present sub-report's own parse.
            required = (
                sub_prefix + "styles.xml",
                sub_prefix + "layout.xml",
                sub_prefix + "datadefinition.xml",
            )
            names = self._zf.namelist()
            missing = [p for p in required if p not in names]
            if missing:
                _logger.warning(
                    "sub-report bundle part(s) %r missing; skipping sub-report", missing
                )
                el.subreport = None
            else:
                el.subreport = PrptBundle._from_zip(self._zf, sub_prefix)
                own_spatial = any(
                    _local(part.tag) == "spatial-styles"
                    for style_node in node if _local(style_node.tag) == "element-style"
                    for part in style_node)
                if not own_spatial:
                    # no placement of its own: the Java engine places the
                    # sub-report by its root layout style, x and y
                    # (tk_prs_form.prpt's signature sub-report: y=12)
                    el.style.x = el.subreport.root_style.x
                    el.style.y = el.subreport.root_style.y
                elif not el.style.x:
                    # a placed banded sub-report is indented by its root
                    # layout x but ignores the root y (the band flows vertically)
                    el.style.x = el.subreport.root_style.x
        return el

    def _load_resource(self, value: Optional[str],
                       resource_type: Optional[str] = None) -> Optional[bytes]:
        """Resolve a static <content> value to image bytes from the bundle.

        resource-type="resource-key" (what Report Designer writes for an
        image embedded in the bundle) is a serialized Pentaho ResourceKey:
        'resourcekey:<loader class>;resources/image.jpeg;<metadata>', the
        metadata a triple-quoted 'l:designtime::original_value=/Users/…/a.jpg'
        (see _resource_key_path). The bundle path is the field after the
        loader class; the metadata names the designer's original file and is
        never a path to read. A key whose part is missing raises: the bundle
        itself is broken.

        resource-type="local-ref" is a path the Java engine loads from the
        report server's filesystem, typically a designer's absolute
        '/Users/…/letterhead.jpg' that does not exist there, so Java draws
        nothing. A relative local-ref naming a bundle entry is read from the
        bundle; anything else renders as an empty image (logged), never from
        the Odoo host's disk.
        """
        value = (value or "").strip()
        if value.startswith("resourcekey:"):
            path = _resource_key_path(value)
            if not path:
                raise UnsupportedFeature("content resource %r" % value[:80])
            try:
                return self._zf.read(self._prefix + path)
            except KeyError:
                raise UnsupportedFeature("content resource file %r not in bundle" % path)
        if resource_type == "local-ref":
            names = set(self._zf.namelist())
            if value and not value.startswith("/") and ":" not in value:
                for candidate in (self._prefix + value, value):
                    if candidate in names:
                        return self._zf.read(candidate)
            _logger.warning("content resource %r is not in the bundle (the Java "
                            "engine cannot load it on a server either); drawing "
                            "nothing", value[:120])
            return None
        raise UnsupportedFeature("content resource %r" % value[:80])

    # ── styles ──────────────────────────────────────────────

    def _parse_style(self, node) -> Style:
        style = Style()
        for part in node:
            pname = _local(part.tag)
            a = _attrs_by_local(part)
            if pname == "spatial-styles":
                style.x = _to_float(a.get("x"))
                style.y = _to_float(a.get("y"))
                y = a.get("y") or ""
                if y.endswith("%") and y[:-1]:
                    # percent of the parent band's height, resolved when the
                    # band is parsed (_resolve_percent_y)
                    style.__dict__["y_pct"] = float(y[:-1])
                style.width = _to_float(a.get("min-width"))
                mw = a.get("min-width")
                if mw and mw.endswith("%") and mw[:-1]:
                    style.width_pct = float(mw[:-1])
                mh = a.get("min-height")
                if mh and mh.endswith("%"):
                    style.height_pct = float(mh[:-1])
                else:
                    style.height = _to_float(mh)
            elif pname == "text-styles":
                explicit = style.__dict__.setdefault("explicit_text", set())
                if "font-face" in a:
                    style.font_face = a["font-face"]
                    explicit.add("font_face")
                if a.get("font-size"):
                    style.font_size = float(a["font-size"])
                    explicit.add("font_size")
                for attr in ("bold", "italic", "underline"):
                    if attr in a:
                        setattr(style, attr, a[attr] == "true")
                        explicit.add(attr)
                if a.get("line-height"):
                    style.line_height = _to_float(a["line-height"]) or None
                    explicit.add("line_height")
                self._apply_color(a, style)
            elif pname == "band-styles":
                style.layout = a.get("layout", style.layout)
            elif pname == "common-styles":
                if "visible" in a:
                    style.visible = a["visible"] != "false"
                # inherited from the band unless set here (Java: inherited keys)
                explicit = style.__dict__.setdefault("explicit_text", set())
                if "alignment" in a:
                    style.align = a["alignment"]
                    explicit.add("align")
                if "vertical-alignment" in a:
                    style.valign = a["vertical-alignment"]
                    explicit.add("valign")
                # dynamic-height may live here or in content-styles
                style.dynamic_height = a.get("dynamic-height") == "true" or style.dynamic_height
                self._apply_bg_color(a, style)
            elif pname == "border-styles":
                self._parse_borders(a, style)
                self._apply_bg_color(a, style)
            elif pname == "content-styles":
                style.dynamic_height = a.get("dynamic-height") == "true" or style.dynamic_height
                style.scale = a.get("scale") == "true" or style.scale
                style.keep_aspect = a.get("keep-aspect-ratio") == "true" or style.keep_aspect
                style.draw_shape = a.get("draw-shape") == "true" or style.draw_shape
                self._apply_bg_color(a, style)
                # Report Designer writes the text colour here (color="white")
                self._apply_color(a, style)
        return style

    @staticmethod
    def _apply_color(a: Dict[str, str], style: Style) -> None:
        """Text colour: explicit, so a band's colour does not override it."""
        if a.get("color"):
            style.color = a["color"]
            style.__dict__.setdefault("explicit_text", set()).add("color")

    @staticmethod
    def _apply_bg_color(a: Dict[str, str], style: Style) -> None:
        # seen on border-styles in real bundles (e.g. a filled "rectangle"
        # separator bar); also accept content-styles/common-styles and the
        # "bg-color" spelling defensively, in case a report puts it there.
        color = a.get("background-color") or a.get("bg-color")
        if color:
            style.bg_color = color

    @staticmethod
    def _parse_borders(a: Dict[str, str], style: Style) -> None:
        all_width = a.get("border-width")
        all_style = a.get("border-style")
        for side in ("top", "bottom", "left", "right"):
            width = _to_float(a.get("border-%s-width" % side), _to_float(all_width))
            bstyle = a.get("border-%s-style" % side) or all_style
            if width > 0:
                style.border_widths[side] = width
            # a side is drawable only when it has both a width and a style
            if width > 0 and bstyle and bstyle != "none":
                style.borders[side] = BorderSide(width=width, style=bstyle)
        for side in ("top", "bottom", "left", "right"):
            pad = a.get("padding-%s" % side, a.get("padding"))
            if pad is not None:
                style.padding[side] = _to_float(pad)

    # ── datadefinition.xml: parameters + query ──────────────

    def _parse_datadefinition(self, root) -> None:
        query_name = None
        for child in root:
            name = _local(child.tag)
            if name == "parameter-definition":
                for p in child:
                    if _local(p.tag) != "plain-parameter":
                        raise UnsupportedFeature("parameter %r" % _local(p.tag))
                    a = _attrs_by_local(p)
                    param = PlainParameter(
                        name=a["name"],
                        mandatory=a.get("mandatory") == "true",
                        ptype=a.get("type", "java.lang.Object"),
                        attrs={
                            _attrs_by_local(attr).get("name", ""): (attr.text or "")
                            for attr in p
                            if _local(attr.tag) == "attribute"
                        },
                    )
                    self.parameters[param.name] = param
            elif name == "parameter-mapping":
                for p in child:
                    if _local(p.tag) != "input-parameter":
                        continue  # output-parameter: results never flow back up
                    a = _attrs_by_local(p)
                    source = a.get("name", "")
                    if source:
                        self.input_mappings.append((source, a.get("alias") or source))
            elif name == "data-source":
                query_name = _attrs_by_local(child).get("report-query")
            elif name == "expression":
                a = _attrs_by_local(child)
                if a.get("name"):
                    self.expressions.append(NamedExpression(
                        name=a["name"], kind=a.get("class"), formula=a.get("formula"),
                        properties={
                            _attrs_by_local(prop).get("name", ""): (prop.text or "")
                            for props in child if _local(props.tag) == "properties"
                            for prop in props if _local(prop.tag) == "property"
                        }))

        if query_name:
            self.query_name = query_name
            self.sql = self._find_sql_query(query_name)

    def _find_sql_query(self, query_name: str) -> Optional[str]:
        ds_prefix = self._prefix + "datasources/"
        for entry in self._zf.namelist():
            if not entry.startswith(ds_prefix) or entry.endswith("/"):
                continue
            try:
                root = ET.fromstring(self._zf.read(entry))
            except ET.ParseError:
                continue
            if _local(root.tag) != "sql-datasource":
                continue
            for qdefs in root:
                if _local(qdefs.tag) != "query-definitions":
                    continue
                for q in qdefs:
                    if _attrs_by_local(q).get("name") == query_name:
                        for sq in q:
                            if _local(sq.tag) == "static-query":
                                return sq.text
        return None

    # ── helpers ─────────────────────────────────────────────

    def has_data_bound_elements(self) -> bool:
        def walk(elements) -> bool:
            for el in elements:
                # a formula reads the row too (a label whose text is a formula)
                if el.field or el.attribute_expressions:
                    return True
                if el.elements and walk(el.elements):
                    return True
            return False

        bands = [
            self.watermark, self.page_header, self.page_footer,
            self.report_header, self.report_footer,
        ]
        # walk the whole nested-group chain — a group-body group carries no
        # details/no_data of its own (empty Bands, harmless to include), the
        # leaf group at the bottom of the chain carries the real content.
        group = self.group
        while group is not None:
            bands.extend([group.header, group.footer, group.details, group.no_data,
                          group.details_header, group.details_footer])
            group = group.child
        return any(walk(b.elements) for b in bands)
