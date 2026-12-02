"""Rich text: elements with core:rich-text-type="text/html".

The Java engine parses such a value with Swing's HTML kit and lays it out as
styled text inside the element's box. This module covers the inline subset
real reports put in their SQL — <b>/<strong>, <i>/<em>, <u>, <s>, <font
color size face>, <span style="…">, <br>, <p>/<div>/<tr> blocks, entities
such as &nbsp; — and turns a value into word-wrapped lines of styled
fragments. Any other tag is dropped and its text kept; the content of
<style>, <script>, <head> and <title> is dropped. Raw tags never print.

Whitespace collapses as in HTML. A block tag starts a new line when the
current one has text (no extra paragraph spacing); <br> always ends a line,
so ``</p><br><p>`` leaves one empty line between two paragraphs. Plain text
without tags lays out exactly like a plain text element.
"""
import re
from collections import namedtuple
from html.parser import HTMLParser
from typing import List, Optional

from reportlab.pdfbase import pdfmetrics

from . import fonts

# one styled stretch of text; size in points, color a raw color string or None
Fmt = namedtuple("Fmt", "face size bold italic underline strike color")

# <font size="1".."7"> in points: Swing's StyleSheet size map
_FONT_SIZES = (8.0, 10.0, 12.0, 14.0, 18.0, 24.0, 36.0)
_CSS_SIZE_KEYWORDS = {
    "xx-small": 8.0, "x-small": 10.0, "small": 12.0, "medium": 14.0,
    "large": 18.0, "x-large": 24.0, "xx-large": 36.0,
}
# tags that start and end a line of their own
_BLOCK_TAGS = {
    "p", "div", "tr", "table", "tbody", "thead", "tfoot", "li", "ul", "ol",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "center", "pre",
    "dl", "dt", "dd", "address", "body", "html",
}
_VOID_TAGS = {"br", "img", "hr", "meta", "link", "input", "col", "area", "base", "wbr"}
_SKIP_CONTENT_TAGS = {"style", "script", "head", "title"}
_SPACE = re.compile(r"([ \t\n\r\f]+)")   # HTML whitespace; &nbsp; is not


class Line(object):
    """One laid-out line: [(text, Fmt)] fragments, their width and the
    largest font size on it (an empty line keeps the size of its font);
    pad_top/pad_bottom: the space its table cell's padding adds above and
    below it (see _cell_padding)."""
    __slots__ = ("fragments", "width", "size", "align", "pad_top", "pad_bottom")

    def __init__(self, size: float, align: Optional[str], pad=(0.0, 0.0)):
        self.fragments = []  # type: List[tuple]
        self.width = 0.0
        self.size = size
        self.align = align
        self.pad_top, self.pad_bottom = pad


# Java's HTML text (Swing's CSS through Pentaho) counts a CSS px in a table
# cell's padding as 72pt, and pads every line of the cell with it — probed
# on the Java server with twg's COE body (padding: 0.08px 0 → each line
# 5.76pt above and below; 1px → 72pt)
PX_POINTS = 72.0


def _px(value: str) -> float:
    m = re.match(r"([0-9.]+)px$", value.strip().lower())
    return float(m.group(1)) * PX_POINTS if m else 0.0


def _cell_padding(css: dict) -> tuple:
    """(top, bottom) points a td/th style adds around each of its lines.
    Only px values (the twg shape, probed); other units add nothing."""
    top = bottom = 0.0
    parts = css.get("padding", "").split()
    if parts:
        top = _px(parts[0])
        bottom = _px(parts[2] if len(parts) > 2 else parts[0])
    if "padding-top" in css:
        top = _px(css["padding-top"])
    if "padding-bottom" in css:
        bottom = _px(css["padding-bottom"])
    return top, bottom


def font_name(fmt: Fmt) -> str:
    return fonts.resolve(fmt.face, fmt.bold, fmt.italic)


def text_width(text: str, fmt: Fmt) -> float:
    return pdfmetrics.stringWidth(text, font_name(fmt), fmt.size)


def _css(style_attr: Optional[str]) -> dict:
    out = {}
    for decl in (style_attr or "").split(";"):
        if ":" in decl:
            key, value = decl.split(":", 1)
            out[key.strip().lower()] = value.strip()
    return out


def _color(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    value = value.strip()
    m = re.match(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$", value, re.I)
    if m:
        return "#%02x%02x%02x" % tuple(min(255, int(g)) for g in m.groups())
    return value


def _font_size_attr(value: str, current: float) -> float:
    value = value.strip()
    try:
        if value[:1] in "+-":
            index = 3 + int(value)
        else:
            index = int(value)
    except ValueError:
        return current
    return _FONT_SIZES[max(1, min(7, index)) - 1]


def _css_size(value: str, current: float) -> float:
    value = value.strip().lower()
    if value in _CSS_SIZE_KEYWORDS:
        return _CSS_SIZE_KEYWORDS[value]
    m = re.match(r"([0-9.]+)\s*(pt|px|em|%)?$", value)
    if not m:
        return current
    number = float(m.group(1))
    unit = m.group(2)
    if unit == "em":
        return current * number
    if unit == "%":
        return current * number / 100.0
    return number  # pt; px at the engine's 72 dpi


def _apply_css(fmt: Fmt, css: dict) -> Fmt:
    changes = {}
    if "color" in css:
        changes["color"] = _color(css["color"])
    if "font-size" in css:
        changes["size"] = _css_size(css["font-size"], fmt.size)
    if "font-family" in css:
        changes["face"] = css["font-family"].split(",")[0].strip().strip("'\"") or fmt.face
    weight = css.get("font-weight", "").lower()
    if weight:
        changes["bold"] = weight in ("bold", "bolder") or (weight.isdigit() and int(weight) >= 600)
    style = css.get("font-style", "").lower()
    if style:
        changes["italic"] = style in ("italic", "oblique")
    decoration = css.get("text-decoration", "").lower()
    if decoration:
        changes["underline"] = "underline" in decoration
        changes["strike"] = "line-through" in decoration
    return fmt._replace(**changes) if changes else fmt


class _Parser(HTMLParser):
    """HTML → tokens: ("text", str, Fmt) | ("br", Fmt) | ("block", align) |
    ("pad", (top, bottom)) — the padding of the table cell lines are in."""

    def __init__(self, base: Fmt, align: Optional[str]):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.tokens = []  # type: List[tuple]
        self._stack = [(None, base, align)]  # (tag, fmt, align)
        self._skip = 0

    @property
    def _fmt(self) -> Fmt:
        return self._stack[-1][1]

    def handle_starttag(self, tag, attrs):
        a = dict((k.lower(), v or "") for k, v in attrs)
        if tag in _SKIP_CONTENT_TAGS:
            self._skip += 1
            return
        if tag == "br":
            self.tokens.append(("br", self._fmt))
            return
        if tag in _VOID_TAGS:
            return
        fmt = self._fmt
        align = self._stack[-1][2]
        if tag in ("b", "strong") or tag in ("h1", "h2", "h3", "h4", "h5", "h6", "th"):
            fmt = fmt._replace(bold=True)
        elif tag in ("i", "em", "cite", "var"):
            fmt = fmt._replace(italic=True)
        elif tag in ("u", "ins"):
            fmt = fmt._replace(underline=True)
        elif tag in ("s", "strike", "del"):
            fmt = fmt._replace(strike=True)
        elif tag == "a" and a.get("href"):
            fmt = fmt._replace(color="blue", underline=True)
        elif tag == "font":
            if a.get("color"):
                fmt = fmt._replace(color=_color(a["color"]))
            if a.get("size"):
                fmt = fmt._replace(size=_font_size_attr(a["size"], fmt.size))
            if a.get("face"):
                fmt = fmt._replace(face=a["face"].split(",")[0].strip() or fmt.face)
        css = _css(a.get("style"))
        fmt = _apply_css(fmt, css)
        block_align = (css.get("text-align") or a.get("align") or "").lower()
        if block_align in ("left", "center", "right", "justify"):
            align = block_align
        self._stack.append((tag, fmt, align))
        if tag in _BLOCK_TAGS:
            self.tokens.append(("block", align))
        elif tag in ("td", "th") and self.tokens and self.tokens[-1][0] == "text":
            self.tokens.append(("text", " ", fmt))  # cells of one row stay apart
        if tag in ("td", "th"):
            self.tokens.append(("pad", _cell_padding(css)))

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self.tokens.append(("br", self._fmt))

    def handle_endtag(self, tag):
        if tag in _SKIP_CONTENT_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if tag in _VOID_TAGS:
            return
        # pop to the matching open tag; a stray close tag changes nothing
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i][0] == tag:
                del self._stack[i:]
                break
        else:
            return
        if tag in _BLOCK_TAGS:
            self.tokens.append(("block", self._stack[-1][2]))
        elif tag in ("td", "th"):
            self.tokens.append(("pad", (0.0, 0.0)))

    def handle_data(self, data):
        if not self._skip and data:
            self.tokens.append(("text", data, self._fmt))


def tokens(html: str, base: Fmt, align: Optional[str] = None) -> List[tuple]:
    parser = _Parser(base, align)
    parser.feed(html or "")
    parser.close()
    return parser.tokens


def plain_text(html: str) -> str:
    """The text a rich value shows, one line per hard/block break."""
    lines = layout(html, Fmt("Helvetica", 10.0, False, False, False, False, None), 1e9)
    return "\n".join("".join(t for t, _f in line.fragments) for line in lines)


def layout(html: str, base: Fmt, width: float, align: Optional[str] = None) -> List[Line]:
    """Word-wrap a rich value to `width`; hard-break words wider than a line."""
    width = max(1.0, width)
    lines = []  # type: List[Line]
    state = {"line": Line(base.size, align), "space": None, "word": [], "align": align,
             "pad": (0.0, 0.0)}

    def end_line():
        lines.append(state["line"])
        state["line"] = Line(base.size, state["align"], state["pad"])
        state["space"] = None

    def add(text, fmt):
        # a line is as tall as its largest font (an empty one keeps its own)
        line = state["line"]
        line.size = max(line.size, fmt.size) if line.fragments else fmt.size
        if line.fragments and line.fragments[-1][1] == fmt:
            line.fragments[-1] = (line.fragments[-1][0] + text, fmt)
        else:
            line.fragments.append((text, fmt))
        line.width += text_width(text, fmt)

    def place_word():
        word = state["word"]
        if not word:
            return
        state["word"] = []
        word_w = sum(text_width(t, f) for t, f in word)
        line = state["line"]
        space = state["space"]
        space_w = text_width(" ", space) if (space is not None and line.fragments) else 0.0
        if line.fragments and line.width + space_w + word_w > width:
            end_line()
            space_w = 0.0
        if space_w:
            add(" ", space)
        state["space"] = None
        if not state["line"].fragments and word_w > width:
            for t, f in _hard_break(word, width):
                if t is None:
                    end_line()
                else:
                    add(t, f)
            return
        for t, f in word:
            add(t, f)

    for token in tokens(html, base, align):
        kind = token[0]
        if kind == "text":
            fmt = token[2]
            for i, part in enumerate(_SPACE.split(token[1])):
                if not part:
                    continue
                if i % 2:  # whitespace
                    place_word()
                    if state["line"].fragments:
                        state["space"] = fmt
                else:
                    state["word"].append((part, fmt))
        elif kind == "br":
            place_word()
            if not state["line"].fragments:
                state["line"].size = token[1].size
            end_line()
        elif kind == "pad":
            # a cell's padding applies to the lines inside it; text already
            # on the current line keeps the padding it started with
            place_word()
            state["pad"] = token[1]
            if not state["line"].fragments:
                state["line"].pad_top, state["line"].pad_bottom = token[1]
        else:  # block boundary
            place_word()
            state["align"] = token[1]
            if state["line"].fragments:
                end_line()
            else:
                state["line"].align = token[1]
    place_word()
    if state["line"].fragments or not lines:
        lines.append(state["line"])
    return lines


def _hard_break(word: List[tuple], width: float) -> List[tuple]:
    """Split a too-wide word into pieces; (None, None) marks a line end."""
    out = []  # type: List[tuple]
    used = 0.0
    for text, fmt in word:
        start = 0
        for i in range(len(text)):
            w = text_width(text[i], fmt)
            if used + w > width and (used > 0 or i > start):
                if i > start:
                    out.append((text[start:i], fmt))
                out.append((None, None))
                start = i
                used = 0.0
            used += w
        if start < len(text):
            out.append((text[start:], fmt))
    return out
