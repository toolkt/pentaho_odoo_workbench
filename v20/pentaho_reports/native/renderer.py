"""Band flow + pagination: renders a parsed .prpt to PDF bytes.

Mirrors what the Pentaho classic engine does for the feature subset the
Piaggio reports use: page bands repeat on every page, the report header
renders once, one optional group partitions consecutive rows, detail rows
flow with page breaks, and the report footer flows after the last row.
"""
import copy
import io
from decimal import Decimal
from typing import List, Optional

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas as rl_canvas

from .bundle import PrptBundle
from .formula import FormulaError, add_numbers, evaluate as evaluate_formula
from .model import Band, BorderSide, Element, Group, NamedExpression, UnsupportedFeature
from .painter import Painter
from .query import prepare_sql
from .formats import format_text_value, format_value
from .richtext import plain_text


def _leaf_group(group: Group) -> Group:
    """Walk a (possibly nested) group's `.child` chain down to the leaf.

    The leaf is the group that carries real `details`/`no_data` content — a
    group parsed from a <group-body> has neither (it only nests another
    group). Single-level reports have `child is None`, so the group itself
    is returned unchanged.
    """
    while group.child is not None:
        group = group.child
    return group


class NativeRenderer:
    """execute_query: callable(sql, params) -> list[dict] (one dict per row)."""

    def __init__(self, execute_query):
        self.execute_query = execute_query

    # ── public API ──────────────────────────────────────────

    def render(self, prpt_bytes: bytes, parameters: dict, output_type: str = "pdf") -> bytes:
        if output_type != "pdf":
            raise UnsupportedFeature("output type %r (native renderer is pdf-only)" % output_type)
        self._rows_cache = {}
        bundle = PrptBundle.from_bytes(prpt_bytes)
        rows = self._fetch_rows(bundle, parameters)
        total_pages = None
        if any(ex.kind == PAGE_OF_PAGES for ex in bundle.expressions):
            # "Page {0} of {1}": lay the report out once to count its pages
            _out, total_pages = self._render_pass(bundle, rows, parameters, None)
        out, _pages = self._render_pass(bundle, rows, parameters, total_pages)
        return out

    def _render_pass(self, bundle: PrptBundle, rows: List[dict], parameters: dict,
                     total_pages: Optional[int]):
        """One layout of the report → (pdf bytes, page count)."""
        buf = io.BytesIO()
        page_w, page_h = bundle.page.size_pt
        c = rl_canvas.Canvas(buf, pagesize=(page_w, page_h))
        painter = Painter(c, page_h)
        first = rows[0] if rows else _empty_row(bundle, parameters, {})
        flow = _Flow(bundle, painter, page_w, page_h, first, total_pages)

        self._emit_report(flow, bundle, rows, parameters)

        flow.finish()
        if c.getPageNumber() == 1 and not c._code:
            # reportlab drops a page nothing was drawn on; the Java engine
            # returns an empty report as one blank page, never a 0-page PDF
            c.showPage()
        c.save()
        return buf.getvalue(), flow.page_no

    # ── data ────────────────────────────────────────────────

    def _fetch_rows(self, bundle: PrptBundle, parameters: dict) -> List[dict]:
        """The report's rows as its elements see them (see _report_rows)."""
        return _report_rows(bundle, self._query_rows(bundle, parameters), parameters)

    def _query_rows(self, bundle: PrptBundle, parameters: dict) -> List[dict]:
        if not bundle.sql or not bundle.has_data_bound_elements():
            return []
        sql, params = prepare_sql(bundle.sql, parameters)
        # sub-report bands are measured and painted separately: cache per
        # bundle + bound parameters so each distinct query hits the database
        # once per render (a mapped sub-report gets new parameters per row)
        cache = getattr(self, "_rows_cache", None)
        try:
            key = (id(bundle), tuple(params))
            hash(key)
        except TypeError:
            key = None
        if cache is not None and key is not None and key in cache:
            return cache[key]
        rows = list(self.execute_query(sql, params))
        if cache is not None and key is not None:
            cache[key] = rows
        return rows

    # ── band sequence ───────────────────────────────────────

    def _emit_report(self, flow: "_Flow", bundle: PrptBundle, rows: List[dict], parameters: dict) -> None:
        empty = _empty_row(bundle, parameters, {})
        first = rows[0] if rows else empty
        last = rows[-1] if rows else empty
        subrenderer = self._subreport_emitter(parameters)
        flow.emit(bundle.report_header, first, subrenderer=subrenderer)

        if not rows:
            # the outer group's no_data is empty for a nested (group-body)
            # report — the real no-data band lives on the innermost (leaf)
            # group, exactly where a leaf top-level group already had it.
            flow.emit(_leaf_group(bundle.group).no_data, empty, subrenderer=subrenderer)
        else:
            self._emit_group(flow, bundle.group, rows, subrenderer)

        flow.emit(bundle.report_footer, last, subrenderer=subrenderer)

    def _emit_group(self, flow: "_Flow", group: Group, rows: List[dict], subrenderer) -> None:
        """Recursively emit one (possibly nested) group level over `rows`.

        Partitions `rows` on this group's own fields; for each partition,
        emits this group's header, then either recurses into the nested
        child group (group-body) or emits the leaf details band per row,
        then emits this group's footer. A leaf top-level group (child is
        None) behaves exactly as the old single-level loop did.
        """
        for part in self._partition_rows(rows, group.fields):
            flow.emit(group.header, part[0], subrenderer=subrenderer)
            if group.child is not None:
                self._emit_group(flow, group.child, part, subrenderer)
            else:
                if group.details_header.elements:
                    flow.emit(group.details_header, part[0], subrenderer=subrenderer)
                for row in part:
                    flow.emit(group.details, row, subrenderer=subrenderer)
                if group.details_footer.elements:
                    flow.emit(group.details_footer, part[-1], subrenderer=subrenderer)
            flow.emit(group.footer, part[-1], subrenderer=subrenderer)

    @staticmethod
    def _partition_rows(rows: List[dict], fields: List[str]) -> List[List[dict]]:
        """Partition rows into consecutive runs of equal key(s) over `fields`."""
        if not fields:
            return [rows]
        groups = []  # type: List[List[dict]]
        current_key = object()
        for row in rows:
            key = tuple(row.get(f) for f in fields)
            if key != current_key:
                groups.append([])
                current_key = key
            groups[-1].append(row)
        return groups

    # ── sub-reports ─────────────────────────────────────────

    def _subreport_emitter(self, parameters: dict):
        def emit_subreport(sub: PrptBundle, painter: Painter, origin_x: float, origin_y: float,
                           master_row: dict, width: Optional[float] = None) -> float:
            # a sub-report whose root style is visible="false" prints nothing
            # (Java: its root style is the sub-report element's own style)
            if sub is None or not sub.root_style.visible:
                return 0.0
            sub_parameters = _subreport_parameters(sub, parameters, master_row)
            rows = self._fetch_rows(sub, sub_parameters)
            first = rows[0] if rows else _empty_row(sub, sub_parameters, master_row)
            last = rows[-1] if rows else first
            # nested sub-reports map from this sub-report's parameters
            inner = self._subreport_emitter(sub_parameters)
            # sub-reports have never honored group header/footer/partitioning
            # (only the details band, for every row) — preserved as-is here.
            # A nested (group-body) sub-report group has no details of its
            # own, so resolve down to the leaf group's details band.
            leaf = _leaf_group(sub.group)
            # the root style's top/bottom padding (and border) insets the
            # content (Java; twg's SOA closing paragraph: padding-top="3")
            y = origin_y + _side_inset(sub.root_style, "top")
            y += _paint_band(sub.report_header, painter, origin_x, y, first, inner, width)
            if rows:
                y += _paint_band(leaf.details_header, painter, origin_x, y, first, inner, width)
            for row in rows:
                y += _paint_band(leaf.details, painter, origin_x, y, row, inner, width)
            if rows:
                y += _paint_band(leaf.details_footer, painter, origin_x, y, last, inner, width)
            y += _paint_band(sub.report_footer, painter, origin_x, y, last, inner, width)
            y += _side_inset(sub.root_style, "bottom")
            # the root style's min-height is the sub-report's minimum height,
            # printed rows or none (Java; twg's PHIC letters)
            height = max(y - origin_y, sub.root_style.height or 0.0)
            # the root style's borders frame the whole sub-report, as wide as
            # the place it sits in (Java; twg's receiving report draws its
            # line table's left, right and bottom rules this way)
            box_w = max(sub.root_style.width or 0.0, width or 0.0)
            if sub.root_style.borders and box_w and height:
                painter.draw_borders((origin_x, origin_y, box_w, height), sub.root_style)
            return height

        def measure_subreport(sub: PrptBundle, origin_x: float, master_row: dict,
                              measurer) -> float:
            if sub is None or not sub.root_style.visible:
                return 0.0
            sub_parameters = _subreport_parameters(sub, parameters, master_row)
            rows = self._fetch_rows(sub, sub_parameters)
            first = rows[0] if rows else _empty_row(sub, sub_parameters, master_row)
            last = rows[-1] if rows else first
            inner = self._subreport_emitter(sub_parameters)
            leaf = _leaf_group(sub.group)
            total = _side_inset(sub.root_style, "top") + _side_inset(sub.root_style, "bottom")
            total += measurer(sub.report_header, first, inner)
            if rows:
                total += measurer(leaf.details_header, first, inner)
            for row in rows:
                total += measurer(leaf.details, row, inner)
            if rows:
                total += measurer(leaf.details_footer, last, inner)
            total += measurer(sub.report_footer, last, inner)
            return max(total, sub.root_style.height or 0.0)

        def subreport_sections(sub: PrptBundle, master_row: dict) -> list:
            """[(band, row, emitter)] in print order: what emit_subreport
            paints, for a flow that places each band itself."""
            if sub is None or not sub.root_style.visible:
                return []
            sub_parameters = _subreport_parameters(sub, parameters, master_row)
            rows = self._fetch_rows(sub, sub_parameters)
            first = rows[0] if rows else _empty_row(sub, sub_parameters, master_row)
            last = rows[-1] if rows else first
            inner = self._subreport_emitter(sub_parameters)
            leaf = _leaf_group(sub.group)
            out = [(sub.report_header, first, inner)]
            if rows:
                out.append((leaf.details_header, first, inner))
            out.extend((leaf.details, row, inner) for row in rows)
            if rows:
                out.append((leaf.details_footer, last, inner))
            out.append((sub.report_footer, last, inner))
            return out

        emit_subreport.measure = measure_subreport
        emit_subreport.sections = subreport_sections
        return emit_subreport


# ── the data row: parameters, columns, named expressions ────

_FUNCTIONS = "org.pentaho.reporting.engine.classic.core.function."
TOTAL_GROUP_SUM = _FUNCTIONS + "TotalGroupSumFunction"
PAGE_OF_PAGES = _FUNCTIONS + "PageOfPagesFunction"
PAGE = _FUNCTIONS + "PageFunction"


def _report_rows(bundle: PrptBundle, rows: List[dict], parameters: dict) -> List[dict]:
    """Rows as Java's data row shows them to elements and formulas.

    The report parameters sit beside the query columns (a column wins over a
    parameter of the same name), then come the datadefinition expressions in
    document order: a formula adds a column per row, a TotalGroupSumFunction
    without a group adds the total of its field over all the rows (Java
    computes Total* functions before it prints, so every row — header to
    footer — sees the total). Other functions are left out.
    """
    out = []
    for r in rows:
        row = dict(parameters)
        row.update(r)
        out.append(row)
    _apply_expressions(bundle, out, out)
    return out


def _empty_row(bundle: PrptBundle, parameters: dict, base: dict) -> dict:
    """The data row of a report with no rows (base: the master row of a
    sub-report): its parameters, and its expressions over no rows."""
    row = dict(parameters)
    row.update(base)
    _apply_expressions(bundle, [row], [])
    return row


def _apply_expressions(bundle: PrptBundle, rows: List[dict], summed: List[dict]) -> None:
    for ex in bundle.expressions:
        if ex.formula:
            for row in rows:
                try:
                    row[ex.name] = evaluate_formula(ex.formula, row)
                except FormulaError:
                    pass
        elif ex.kind == TOTAL_GROUP_SUM and not ex.properties.get("group"):
            field = ex.properties.get("field")
            total = add_numbers([r.get(field) for r in summed
                                 if isinstance(r.get(field), (int, float, Decimal))
                                 and not isinstance(r.get(field), bool)])
            if not isinstance(total, Decimal):
                total = Decimal(repr(total)) if isinstance(total, float) else Decimal(total)
            for row in rows:
                row[ex.name] = total


def _page_text(ex: NamedExpression, page: int, total_pages: Optional[int]):
    if ex.kind == PAGE:
        return page
    fmt = ex.properties.get("format") or "{0} / {1}"
    return fmt.replace("{0}", str(page)).replace("{1}", str(total_pages or page))


def _subreport_parameters(sub: PrptBundle, parameters: dict, master_row: dict) -> dict:
    """The parameters a sub-report query sees, per its <parameter-mapping>.

    Each ``<input-parameter name alias>`` copies the master's current row
    field (or, failing that, master parameter) ``name`` into the sub-report
    as ``alias``; ``name="*"`` imports every master field and parameter under
    its own name. A mapped source the master does not have arrives as NULL,
    as in the Java engine. The master's parameters (ids, user_id, ...) stay
    visible so bundles without a mapping keep working as before.
    """
    mappings = getattr(sub, "input_mappings", None)
    if not mappings:
        return parameters
    master = dict(parameters)
    master.update(master_row or {})
    sub_parameters = dict(parameters)
    for source, alias in mappings:
        if source == "*":
            sub_parameters.update(master)
        else:
            sub_parameters[alias] = master.get(source)
    return sub_parameters


# ── band measurement & painting ─────────────────────────────


_STATIC = object()


def _expression_value(el: Element, row: dict):
    """The element's value from its core attribute-expressions, or _STATIC.

    A ``value`` formula's result is what the element prints (formatted by its
    own format), as the Java engine does for the BIR invoices' footer
    amounts, which carry the same formula as both ``field`` and ``value``. A
    ``field`` formula alone counts only when it names a column of the row. A
    formula outside the supported subset leaves the static value alone.
    """
    value_formula = field_formula = None
    for name, formula in el.attribute_expressions:
        if name == "value":
            value_formula = formula
        elif name == "field":
            field_formula = formula
    try:
        if value_formula is not None:
            return evaluate_formula(value_formula, row)
        if field_formula is not None:
            column = evaluate_formula(field_formula, row)
            if isinstance(column, str) and column in row:
                return row[column]
    except FormulaError:
        pass
    return _STATIC


def _element_text(el: Element, row: dict) -> str:
    value = _expression_value(el, row) if el.attribute_expressions else _STATIC
    if el.kind == "label":
        if value is _STATIC:
            return el.value or ""
        return "" if value is None else format_text_value(value)
    if value is _STATIC:
        value = row.get(el.field) if el.field else None
    if value is None and el.null_value is not None:
        return el.null_value
    if el.kind == "text-field" and not el.fmt:
        return format_text_value(value)
    return format_value(value, el.fmt)


def _is_html(el: Element) -> bool:
    return (el.rich_text or "").strip().lower() == "text/html"


def _measure_text(el: Element, painter: Painter, text: str, width: float) -> float:
    """Height of an element's text in a box `width` wide, insets included."""
    if _is_html(el):
        return painter.measure_rich(text, el.style, width)
    return painter.measure_text(text, el.style, width)


def _side_inset(style, side: str) -> float:
    """Content inset of one band side: padding + border width (Java box model)."""
    border = style.borders.get(side)
    return style.padding.get(side, 0.0) + (border.width if border else 0.0)


def _row_styled(el: Element, row: dict) -> Element:
    """The element with its style-expression formulas applied for this row.

    Supports the keys the bundles use: visible, border-<side>-style (a
    border whose style comes only from a formula keeps its parsed width) and
    font-size.
    A formula outside the supported subset leaves the static style alone.
    """
    if not el.style_expressions:
        return el
    styled = copy.copy(el)
    styled.style = copy.copy(el.style)
    styled.style.borders = dict(el.style.borders)
    for key, formula in el.style_expressions:
        try:
            value = evaluate_formula(formula, row)
        except FormulaError:
            continue
        if key == "visible":
            styled.style.visible = value is True or str(value).lower() == "true"
        elif key.startswith("border-") and key.endswith("-style"):
            side = key[len("border-"):-len("-style")]
            width = el.style.border_widths.get(side, 0.0)
            if value in (None, False, "", "none") or not width:
                styled.style.borders.pop(side, None)
            else:
                styled.style.borders[side] = BorderSide(width=width, style=str(value))
        elif key == "font-size":
            try:
                styled.style.font_size = float(value)
            except (TypeError, ValueError):
                pass
    return styled


_TEXT_KINDS = ("label", "text-field", "number-field", "date-field")
# band layouts that place children in order and ignore their x/y
_FLOW_LAYOUTS = ("row", "block")


_FIELD_KINDS = ("text-field", "number-field", "date-field")


def _all_null_row(band, row: dict) -> bool:
    """A plain band of data fields whose values are all NULL takes no space.

    Probed on the Java server with twg's payslip earnings (a LEFT JOIN row of
    NULLs): such a row printed nothing and took no height, while a row with
    one value, or an empty string, took its full height. Kept to the probed
    shape — only field elements, none with a null-value, border, background
    or expression, in a band with no own height, border or background.
    """
    style = band.style
    if not band.elements or style.height or style.borders or style.bg_color:
        return False
    for el in band.elements:
        if (el.kind not in _FIELD_KINDS or not el.field or el.null_value is not None
                or el.attribute_expressions or el.style.borders or el.style.bg_color
                or row.get(el.field) is not None):
            return False
    return True


def _band_height(band: Band, painter: Painter, row: dict, measure_sub=None) -> float:
    """Height of a band instance = max bottom edge of its content (+ insets).

    A row band is as tall as its tallest child, a block band as tall as its
    children stacked (see _flow_children); every other layout is a canvas.
    """
    if not band.style.visible or _all_null_row(band, row):
        return 0.0
    content = 0.0
    if band.style.layout in _FLOW_LAYOUTS:
        heights = [h for _c, _w, h in _flow_children(band, painter, row, measure_sub)]
        if heights:
            content = max(heights) if band.style.layout == "row" else sum(heights)
    else:
        for el in band.elements:
            el = _row_styled(el, row)
            if not el.style.visible:
                continue  # invisible elements take no space (Java default)
            content = max(content, el.style.y + _element_height(el, painter, row, measure_sub))
    if band.elements:
        content += _side_inset(band.style, "top") + _side_inset(band.style, "bottom")
    return max(band.style.height, content)


def _element_height(el: Element, painter: Painter, row: dict, measure_sub=None) -> float:
    if el.kind == "band":
        inner = _band_height(Band(elements=el.elements, style=el.style), painter, row, measure_sub)
        return inner
    if el.kind == "sub-report":
        if measure_sub is None:
            return 0.0
        def measurer(band: Band, band_row: dict, sub_emitter=None) -> float:
            return _band_height(band, painter, band_row,
                                measure_sub if sub_emitter is None else sub_emitter)
        return measure_sub.measure(el.subreport, el.style.x, row, measurer)
    if el.style.height_pct is not None:
        # a percentage min-height resolves against the containing band, so it
        # contributes nothing on its own — but its text still takes its
        # height and pushes the band taller, dynamic-height or not (a details
        # row built only from "100%" cells is as tall as its tallest cell;
        # Java, twg's receiving report lines)
        if el.kind in ("label", "text-field", "number-field", "date-field"):
            text = _element_text(el, row)
            if text:
                return _measure_text(el, painter, text, el.style.width)
        return 0.0
    height = el.style.height
    if el.style.dynamic_height and el.kind in ("label", "text-field", "number-field", "date-field"):
        text = _element_text(el, row)
        if text:
            height = max(height, _measure_text(el, painter, text, el.style.width))
    return height


def _flow_children(band, painter: Painter, row: dict, measure_sub=None,
                   width: Optional[float] = None) -> list:
    """[(child, width, height)] of the visible children of a row/block band.

    Both layouts place children in document order and ignore their x and y
    (the Java engine's row and block layouts):

    * row: left to right, each child as wide as its min-width;
    * block: top to bottom, each child as wide as the band (its min-width
      when that is wider, or when the band's width is unknown).

    A percentage min-height cannot resolve against a band whose height is
    itself the result of this layout, so such a text child takes its content
    height (wrapped text + insets): a details row built from "100%" cells is
    as tall as its tallest cell, and the cells then fill that height.
    `band` is a Band or a band Element (both have .style and .elements).
    """
    inner_w = _inner_width(band.style, width or band.style.width)
    placed = []
    for child in band.elements:
        child = _row_styled(child, row)
        if not child.style.visible:
            continue  # invisible children take no space (Java default)
        if band.style.layout == "block" and inner_w:
            child_w = max(child.style.width, inner_w)
        else:
            child_w = child.style.width
        if child.style.height_pct is not None and child.kind in _TEXT_KINDS:
            text = _element_text(child, row)
            if text:
                child_h = _measure_text(child, painter, text, child_w)
            else:
                child_h = _side_inset(child.style, "top") + _side_inset(child.style, "bottom")
        else:
            child_h = _element_height(child, painter, row, measure_sub)
        placed.append((child, child_w, child_h))
    return placed


def _paint_band(band: Band, painter: Painter, origin_x: float, origin_y: float, row: dict,
                emit_sub=None, avail_w: Optional[float] = None) -> float:
    """avail_w: width the band may fill (page content width for top-level bands)."""
    if not band.style.visible:
        return 0.0
    band_h = _band_height(band, painter, row, emit_sub)
    band_box = (origin_x + band.style.x, origin_y, band.style.width, band_h)
    if band.style.width:
        painter.draw_borders(band_box, band.style)
    if band.style.layout in _FLOW_LAYOUTS:
        _paint_flow_children(band, painter, origin_x + band.style.x, origin_y,
                             band.style.width or avail_w, band_h, row, emit_sub)
        return band_h

    cx = origin_x + band.style.x + _side_inset(band.style, "left")
    cy = origin_y + _side_inset(band.style, "top")
    inner_w = _inner_width(band.style, band.style.width or avail_w)
    for el in band.elements:
        _paint_element(el, painter, cx, cy, band_h, row, emit_sub, inner_w)
    return band_h


def _inner_width(style, width: Optional[float]) -> Optional[float]:
    if not width:
        return None
    return width - _side_inset(style, "left") - _side_inset(style, "right")


def _natural_width(el: Element, painter: Painter, row: dict) -> float:
    """Width an inline child takes when it sets none: its text plus insets."""
    if el.style.width or el.kind not in ("label", "text-field", "number-field", "date-field"):
        return el.style.width
    font, size = painter._font(el.style)
    text = _element_text(el, row)
    if _is_html(el):
        text = plain_text(text).replace("\n", " ")
    return (pdfmetrics.stringWidth(text, font, size)
            + _side_inset(el.style, "left") + _side_inset(el.style, "right"))


def _paint_flow_children(el: Element, painter: Painter, x: float, y: float, width: float,
                        band_h: float, row: dict, emit_sub=None) -> None:
    """Children of a row/inline/block band are placed in order, their own x
    ignored.

    layout="row": side by side, each child takes its min-width, from the
    band's left edge (ap_voucher.prpt's journal-line column captions); y is
    ignored and a percentage height fills the row.
    layout="block": stacked top to bottom at the band's full width, y
    ignored (see _flow_children).
    layout="inline": each child is as wide as its content and the line is
    placed by the band's alignment (ap_voucher.prpt: "Bill Total : Php " +
    the amount, right-aligned).
    """
    if el.style.layout in _FLOW_LAYOUTS:
        cx = x + _side_inset(el.style, "left")
        cy = y + _side_inset(el.style, "top")
        inner_h = band_h - _side_inset(el.style, "top") - _side_inset(el.style, "bottom")
        for child, child_w, child_h in _flow_children(el, painter, row, emit_sub, width):
            placed = copy.copy(child)
            placed.style = copy.copy(child.style)
            placed.style.x, placed.style.y, placed.style.width = 0.0, 0.0, child_w
            placed.style.width_pct = None
            if el.style.layout == "row":
                _paint_element(placed, painter, cx, cy, inner_h, row, emit_sub)
                cx += child_w
            else:
                _paint_element(placed, painter, cx, cy, child_h, row, emit_sub, child_w)
                cy += child_h
        return
    children = [c for c in (_row_styled(c, row) for c in el.elements) if c.style.visible]
    inline = el.style.layout == "inline"
    widths = [_natural_width(c, painter, row) if inline else c.style.width for c in children]
    offset = 0.0
    if inline:
        inner_w = _inner_width(el.style, width) or sum(widths)
        slack = max(0.0, inner_w - sum(widths))
        align = el.style.align or "left"
        offset = slack if align == "right" else slack / 2.0 if align == "center" else 0.0
    cx = x + _side_inset(el.style, "left") + offset
    cy = y + _side_inset(el.style, "top")
    for child, child_w in zip(children, widths):
        placed = copy.copy(child)
        placed.style = copy.copy(child.style)
        placed.style.x, placed.style.width = 0.0, child_w
        _paint_element(placed, painter, cx, cy, band_h, row, emit_sub)
        cx += child_w


def _paint_element(el: Element, painter: Painter, origin_x: float, origin_y: float,
                   band_h: float, row: dict, emit_sub=None,
                   avail_w: Optional[float] = None) -> None:
    el = _row_styled(el, row)
    if not el.style.visible:
        return
    x = origin_x + el.style.x
    y = origin_y + el.style.y

    if el.kind == "band":
        inner = Band(elements=el.elements, style=el.style)
        # nested band: origin shifts by position + its own insets
        nested_h = _band_height(inner, painter, row, emit_sub)
        width = el.style.width
        if el.style.width_pct is not None and avail_w:
            width = avail_w * el.style.width_pct / 100.0 - el.style.x
        box = (x, y, width, nested_h)
        painter.fill_background(box, el.style)
        painter.draw_borders(box, el.style)
        if el.style.layout in ("inline", "row", "block"):
            _paint_flow_children(el, painter, x, y, width, nested_h, row, emit_sub)
            return
        cx = x + _side_inset(el.style, "left")
        cy = y + _side_inset(el.style, "top")
        inner_w = _inner_width(el.style, width)
        for child in el.elements:
            _paint_element(child, painter, cx, cy, nested_h, row, emit_sub, inner_w)
        return

    if el.kind == "sub-report":
        if emit_sub is not None:
            emit_sub(el.subreport, painter, x, y, row,
                     avail_w - el.style.x if avail_w else None)
        return

    if el.style.height_pct is not None:
        height = band_h * el.style.height_pct / 100.0 - el.style.y
    else:
        height = _element_height(el, painter, row)

    box = (x, y, el.style.width, height)
    painter.fill_background(box, el.style)

    if el.kind == "horizontal-line":
        painter.draw_hline(box, el.style)
        return
    if el.kind == "vertical-line":
        painter.draw_vline(box, el.style)
        return
    if el.kind == "rectangle":
        painter.draw_rect(box, el.style)
        return
    if el.kind == "content":
        painter.draw_borders(box, el.style)
        painter.draw_image(box, el.resource, el.style)
        return
    if el.kind == "content-field":
        painter.draw_borders(box, el.style)
        painter.draw_image(box, row.get(el.field) if el.field else None, el.style)
        return
    if el.kind in ("simple-barcodes", "simple-barcode"):
        painter.draw_barcode(box, row.get(el.field), el.barcode_type, el.style)
        return

    # label / text-field / number-field / date-field
    painter.draw_borders(box, el.style)
    if _is_html(el):
        painter.draw_rich(box, _element_text(el, row), el.style)
    else:
        painter.draw_text(box, _element_text(el, row), el.style)


class _Flow:
    """Vertical flow of bands over pages, with repeating page header/footer."""

    def __init__(self, bundle: PrptBundle, painter: Painter, page_w: float, page_h: float,
                 page_band_row: dict, total_pages: Optional[int] = None):
        self.bundle = bundle
        self.page_no = 0
        self.total_pages = total_pages
        self.page_functions = [ex for ex in bundle.expressions if ex.kind in (PAGE, PAGE_OF_PAGES)]
        self.painter = painter
        self.page_w = page_w
        self.page_h = page_h
        self.page_band_row = page_band_row
        m_top, m_left, m_bottom, m_right = bundle.page.margins
        self.margin_left = m_left
        self.margin_top = m_top
        self.header_h = _band_height(bundle.page_header, painter, page_band_row)
        self.footer_h = _band_height(bundle.page_footer, painter, page_band_row)
        self.content_top = m_top + self.header_h
        self.content_bottom = page_h - m_bottom - self.footer_h
        self.cursor = None  # type: Optional[float]  — None → page not started yet
        # the sub-report being flowed band by band (see _split): a page that
        # starts while it prints takes ITS page header and footer (Java)
        self.active_sub = None  # type: Optional[PrptBundle]

    def _page_row(self, base: Optional[dict] = None) -> dict:
        """The page bands' row, with this page's PageFunction/PageOfPages values.

        `base`: the row the page header sees — the first row printed on the
        page (Java; twg's loan report names the loan from a column that is
        NULL on some rows: page 2's header showed it, page 1's did not)."""
        base = self.page_band_row if base is None else base
        if not self.page_functions:
            return base
        row = dict(base)
        for ex in self.page_functions:
            row[ex.name] = _page_text(ex, self.page_no, self.total_pages)
        return row

    def _start_page(self, header_row: Optional[dict] = None) -> None:
        self.page_no += 1
        row = self._page_row()
        # the watermark sits behind everything on every page and takes no
        # space in the flow (delivery_receipt_owner.prpt draws its whole
        # line grid and signature block there)
        if self.bundle.watermark.elements:
            _paint_band(self.bundle.watermark, self.painter, self.margin_left, self.margin_top,
                        row)
        # a page that starts inside a flowed sub-report has the sub-report's
        # page bands, not the master's (Java: twg's PHIC letter prints its
        # letterhead on page 1 only; the next pages start at the top margin)
        source = self.active_sub or self.bundle
        header, footer = source.page_header, source.page_footer
        m_top, _m_left, m_bottom, _m_right = self.bundle.page.margins
        header_row = self._page_row(header_row)
        self.content_top = m_top + _band_height(header, self.painter, header_row)
        self.content_bottom = self.page_h - m_bottom - _band_height(footer, self.painter, row)
        _paint_band(header, self.painter, self.margin_left, self.margin_top, header_row)
        if footer.elements:
            _paint_band(footer, self.painter, self.margin_left, self.content_bottom, row)
        self.cursor = self.content_top

    def emit(self, band: Band, row: dict, subrenderer=None,
             page_row: Optional[dict] = None) -> None:
        """page_row: the master report's row, for the page header, while a
        sub-report's bands are flowed (defaults to `row`)."""
        page_row = row if page_row is None else page_row
        height = _band_height(band, self.painter, row, subrenderer)
        if height <= 0 and not band.elements:
            return
        if self.cursor is None:
            self._start_page(page_row)
        if self.cursor + height > self.content_bottom and self._split(band, row, subrenderer,
                                                                       page_row):
            return
        if self.cursor + height > self.content_bottom and self.cursor > self.content_top:
            self.painter.c.showPage()
            self._start_page(page_row)
        m_top, m_left, m_bottom, m_right = self.bundle.page.margins
        _paint_band(band, self.painter, self.margin_left, self.cursor, row, subrenderer,
                    self.page_w - m_left - m_right)
        self.cursor += height

    def _split(self, band, row: dict, subrenderer, page_row: dict) -> bool:
        """Flow a block band that holds a sub-report child by child, the
        sub-report band by band, so its rows continue on the next page as in
        Java (twg's PHIC letters: a block report header of [letter body,
        remittance table]). Painted whole, the rows ran off the page.

        Only a plain block band (no borders, background or insets) whose
        children are bands and sub-reports; anything else keeps the old
        whole-band placement.
        """
        style = band.style
        if (subrenderer is None or style.layout != "block" or style.borders
                or style.bg_color or any(_side_inset(style, s) for s in ("top", "bottom"))):
            return False
        children = [c for c in (_row_styled(c, row) for c in band.elements) if c.style.visible]
        if not any(c.kind == "sub-report" for c in children):
            return False
        if any(c.kind not in ("band", "sub-report") for c in children):
            return False
        for child in children:
            if child.kind == "band":
                child_style = copy.copy(child.style)
                child_style.x = child_style.y = 0.0
                self.emit(Band(elements=child.elements, style=child_style), row, subrenderer,
                          page_row)
            else:
                outer, self.active_sub = self.active_sub, child.subreport
                try:
                    for sub_band, sub_row, inner in subrenderer.sections(child.subreport, row):
                        self.emit(sub_band, sub_row, inner, page_row)
                finally:
                    self.active_sub = outer
        return True

    def finish(self) -> None:
        if self.cursor is None:
            self._start_page()
