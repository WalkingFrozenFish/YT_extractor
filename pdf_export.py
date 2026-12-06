"""Create styled PDF notes without launching a browser."""

from __future__ import annotations

import html
import re
import textwrap
from html.parser import HTMLParser
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    Image,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


_INLINE_MATH_MARKER = re.compile(r"POTROHITELINLINE\d{5}END")


def _read_latex_group(source: str, start: int) -> tuple[str, int]:
    """Read a brace group (or one unbraced character) starting at *start*."""
    while start < len(source) and source[start].isspace():
        start += 1
    if start >= len(source):
        return "", start
    if source[start] != "{":
        return source[start], start + 1
    depth = 1
    index = start + 1
    content_start = index
    while index < len(source) and depth:
        if source[index] == "\\":
            index += 2
            continue
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
        index += 1
    return source[content_start:index - 1], index


def _latex_to_markup(expression: str) -> str:
    """Render common LaTeX math notation as readable ReportLab paragraph markup."""
    symbols = {
        "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "Delta": "Δ",
        "epsilon": "ε", "varepsilon": "ϵ", "eta": "η", "theta": "θ", "lambda": "λ",
        "mu": "μ", "nu": "ν", "pi": "π", "rho": "ρ", "sigma": "σ", "Sigma": "Σ",
        "tau": "τ", "phi": "φ", "varphi": "ϕ", "omega": "ω", "Omega": "Ω",
        "infty": "∞", "cdot": "·", "times": "×", "div": "÷", "pm": "±",
        "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "neq": "≠", "approx": "≈",
        "propto": "∝", "sum": "∑", "prod": "∏", "int": "∫", "partial": "∂",
        "nabla": "∇", "rightarrow": "→", "leftarrow": "←", "Rightarrow": "⇒",
        "mathbb": "", "mathrm": "", "mathbf": "", "text": "", "operatorname": "",
        "{": "{", "}": "}", "|": "|", "%": "%", "_": "_", "#": "#",
    }

    def convert(source: str) -> str:
        output: list[str] = []
        index = 0
        while index < len(source):
            char = source[index]
            if char == "\\":
                index += 1
                if index >= len(source):
                    break
                if source[index].isalpha():
                    command_start = index
                    while index < len(source) and source[index].isalpha():
                        index += 1
                    command = source[command_start:index]
                else:
                    command = source[index]
                    index += 1
                if command in {"frac", "dfrac", "tfrac"}:
                    numerator, index = _read_latex_group(source, index)
                    denominator, index = _read_latex_group(source, index)
                    output.append(f"({convert(numerator)})⁄({convert(denominator)})")
                elif command == "sqrt":
                    radicand, index = _read_latex_group(source, index)
                    output.append(f"√({convert(radicand)})")
                elif command in {"left", "right", ",", ";", "!", "quad", "qquad"}:
                    if command in {"quad", "qquad"}:
                        output.append(" ")
                elif command in {"text", "mathrm", "mathbf", "operatorname", "mathbb"}:
                    group, index = _read_latex_group(source, index)
                    if command == "mathbb" and group.strip() == "R":
                        output.append("ℝ")
                    else:
                        output.append(convert(group))
                elif command in symbols:
                    output.append(html.escape(symbols[command]))
                else:
                    # Keep unknown commands visible instead of silently losing their meaning.
                    output.append(html.escape("\\" + command))
                continue
            if char in "_^":
                group, index = _read_latex_group(source, index + 1)
                tag = "sub" if char == "_" else "super"
                output.append(f"<{tag}>{convert(group)}</{tag}>")
                continue
            if char in "{}":
                index += 1
                continue
            output.append("&#160;" if char == " " else html.escape(char))
            index += 1
        return "".join(output)

    return convert(expression.strip())


def _prepare_markdown_math(markdown_text: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """Protect math from Markdown parsing and return inline/block formula maps."""
    inline_math: dict[str, str] = {}
    block_math: dict[str, str] = {}
    counter = 0
    code_pattern = re.compile(r"(?ms)^(`{3,}|~{3,}).*?^\1[ \t]*$|(?<!`)`+[^`\n]+`+(?!`)")

    def protect_math(text: str) -> str:
        nonlocal counter

        def block_replacement(match: re.Match[str]) -> str:
            nonlocal counter
            marker = f"POTROHITELBLOCK{counter:05d}END"
            block_math[marker] = match.group(1).strip()
            counter += 1
            return f'\n<div class="potrohitel-math-display" data-math-id="{marker}"></div>\n'

        text = re.sub(r"(?ms)^[ \t]*\$\$\s*\n?(.*?)\n?[ \t]*\$\$[ \t]*$", block_replacement, text)

        def inline_replacement(match: re.Match[str]) -> str:
            nonlocal counter
            marker = f"POTROHITELINLINE{counter:05d}END"
            inline_math[marker] = (match.group(1) or match.group(2) or "").strip()
            counter += 1
            return marker

        text = re.sub(r"\\\((.+?)\\\)|(?<!\$)\$(?!\$)([^\n$]+?)(?<!\$)\$(?!\$)",
                      lambda match: inline_replacement(match), text)
        return text

    pieces: list[str] = []
    previous = 0
    for match in code_pattern.finditer(markdown_text):
        pieces.append(protect_math(markdown_text[previous:match.start()]))
        pieces.append(match.group(0))
        previous = match.end()
    pieces.append(protect_math(markdown_text[previous:]))
    return "".join(pieces), inline_math, block_math


FONT_CANDIDATES = {
    "regular": [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ],
    "bold": [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ],
    "italic": [
        "/System/Library/Fonts/Supplemental/Arial Italic.ttf",
        "/Library/Fonts/Arial Italic.ttf",
        "C:/Windows/Fonts/ariali.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Italic.ttf",
    ],
    "bold_italic": [
        "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf",
        "/Library/Fonts/Arial Bold Italic.ttf",
        "C:/Windows/Fonts/arialbi.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-BoldItalic.ttf",
    ],
    "mono": [
        "/System/Library/Fonts/Supplemental/Courier New.ttf",
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
    ],
}


def _first_font(kind: str) -> Path | None:
    return next((Path(path) for path in FONT_CANDIDATES[kind] if Path(path).is_file()), None)


def _register_fonts() -> tuple[str, str, str, str, str]:
    selected = {kind: _first_font(kind) for kind in FONT_CANDIDATES}
    regular = selected["regular"]
    if regular is None:
        raise RuntimeError(
            "Не найден шрифт TrueType с поддержкой кириллицы. Установи Arial или DejaVu Sans и повтори экспорт."
        )

    names = {
        "regular": "Potrohitel",
        "bold": "Potrohitel-Bold",
        "italic": "Potrohitel-Italic",
        "bold_italic": "Potrohitel-BoldItalic",
        "mono": "Potrohitel-Mono",
    }
    selected["bold"] = selected["bold"] or regular
    selected["italic"] = selected["italic"] or regular
    selected["bold_italic"] = selected["bold_italic"] or selected["bold"]
    selected["mono"] = selected["mono"] or regular
    for kind, name in names.items():
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(selected[kind])))
    pdfmetrics.registerFontFamily(
        "Potrohitel",
        normal=names["regular"],
        bold=names["bold"],
        italic=names["italic"],
        boldItalic=names["bold_italic"],
    )
    return names["regular"], names["bold"], names["italic"], names["bold_italic"], names["mono"]


def _styles(fonts: tuple[str, str, str, str, str]) -> dict[str, ParagraphStyle]:
    regular, bold, italic, _bold_italic, mono = fonts
    return {
        "body": ParagraphStyle(
            "PotrohitelBody", fontName=regular, fontSize=10.5, leading=15,
            textColor=colors.HexColor("#18212f"), spaceAfter=8, wordWrap="CJK",
        ),
        "title": ParagraphStyle(
            "PotrohitelTitle", parent=None, fontName=bold, fontSize=23, leading=29,
            textColor=colors.HexColor("#123047"), spaceAfter=12, keepWithNext=True,
        ),
        "h2": ParagraphStyle(
            "PotrohitelH2", fontName=bold, fontSize=17, leading=22,
            textColor=colors.HexColor("#123047"), spaceBefore=18, spaceAfter=8, keepWithNext=True,
        ),
        "h3": ParagraphStyle(
            "PotrohitelH3", fontName=bold, fontSize=12.5, leading=17,
            textColor=colors.HexColor("#24475a"), spaceBefore=12, spaceAfter=5, keepWithNext=True,
        ),
        "h4": ParagraphStyle(
            "PotrohitelH4", fontName=bold, fontSize=11, leading=15,
            textColor=colors.HexColor("#24475a"), spaceBefore=8, spaceAfter=4, keepWithNext=True,
        ),
        "quote": ParagraphStyle(
            "PotrohitelQuote", fontName=italic, fontSize=9.5, leading=14,
            textColor=colors.HexColor("#435365"), leftIndent=12, rightIndent=8,
            borderColor=colors.HexColor("#2b8aa2"), borderWidth=2, borderPadding=7,
            backColor=colors.HexColor("#f0f6f8"), spaceBefore=5, spaceAfter=10,
        ),
        "image_caption": ParagraphStyle(
            "PotrohitelImageCaption", fontName=italic, fontSize=8.5, leading=11,
            textColor=colors.HexColor("#64748b"), alignment=1, spaceAfter=10,
        ),
        "code": ParagraphStyle(
            "PotrohitelCode", fontName=mono, fontSize=8.3, leading=11,
            textColor=colors.HexColor("#18212f"), backColor=colors.HexColor("#f4f6f8"),
            leftIndent=7, rightIndent=7, borderPadding=6, spaceBefore=4, spaceAfter=8,
            wordWrap="CJK", splitLongWords=1,
        ),
        "math_display": ParagraphStyle(
            "PotrohitelMathDisplay", fontName=italic, fontSize=13, leading=19,
            textColor=colors.HexColor("#183b56"), alignment=1, wordWrap="CJK",
        ),
        "cell": ParagraphStyle(
            "PotrohitelCell", fontName=regular, fontSize=8.7, leading=12,
            textColor=colors.HexColor("#18212f"), wordWrap="CJK",
        ),
        "cell_header": ParagraphStyle(
            "PotrohitelCellHeader", fontName=bold, fontSize=8.7, leading=12,
            textColor=colors.HexColor("#123047"), wordWrap="CJK",
        ),
    }


class _MarkdownParser(HTMLParser):
    """Turn Markdown's generated HTML into ReportLab flowables."""

    def __init__(
        self,
        root: Path,
        styles: dict[str, ParagraphStyle],
        max_width: float,
        inline_math: dict[str, str] | None = None,
        block_math: dict[str, str] | None = None,
    ) -> None:
        super().__init__(convert_charrefs=True)
        self.root = root
        self.styles = styles
        self.max_width = max_width
        self.inline_math = inline_math or {}
        self.block_math = block_math or {}
        self.flowables: list[object] = []
        self.block_kind: str | None = None
        self.block: list[str] = []
        self.pre_text: list[str] | None = None
        self.pre_language = ""
        self.quote_depth = 0
        self.lists: list[dict[str, object]] = []
        self.list_bullet: str | None = None
        self.rows: list[list[Paragraph]] | None = None
        self.row: list[Paragraph] | None = None
        self.cell: list[str] | None = None
        self.cell_is_header = False

    def _sink(self) -> list[str] | None:
        if self.pre_text is not None:
            return self.pre_text
        if self.cell is not None:
            return self.cell
        if self.block_kind is not None:
            return self.block
        return None

    def _begin_block(self, kind: str) -> None:
        if self.block_kind is None:
            self.block_kind = kind
            self.block = []

    def _emit_block(self) -> None:
        if self.block_kind is None:
            return
        markup = "".join(self.block).strip()
        kind = self.block_kind
        self.block_kind = None
        self.block = []
        if not markup:
            return
        if kind == "li":
            self.flowables.append(Paragraph(markup, self.styles["body"], bulletText=self.list_bullet or "•"))
            self.list_bullet = None
            return
        style_name = {"h1": "title", "h2": "h2", "h3": "h3", "h4": "h4", "h5": "h4", "h6": "h4", "quote": "quote"}.get(kind, "body")
        self.flowables.append(Paragraph(markup, self.styles[style_name]))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "div" and "potrohitel-math-display" in (attributes.get("class") or ""):
            marker = attributes.get("data-math-id") or ""
            expression = self.block_math.get(marker)
            if expression is not None:
                self._append_math_block(expression)
            return
        sink = self._sink()
        if tag == "table":
            self.rows = []
            return
        if tag == "tr" and self.rows is not None:
            self.row = []
            return
        if tag in {"td", "th"} and self.rows is not None:
            self.cell = []
            self.cell_is_header = tag == "th"
            return
        if tag == "pre":
            self.pre_text = []
            self.pre_language = ""
            return
        if self.pre_text is not None:
            if tag == "code":
                match = re.search(r"(?:^|\s)language-([\w+#.-]+)", attributes.get("class") or "")
                if match:
                    self.pre_language = match.group(1)
            return
        if tag in {"ul", "ol"}:
            self.lists.append({"kind": tag, "count": 0})
            return
        if tag == "blockquote":
            self.quote_depth += 1
            if sink is None:
                self._begin_block("quote")
            return
        if tag == "li":
            if self.lists:
                listing = self.lists[-1]
                listing["count"] = int(listing["count"]) + 1
                self.list_bullet = f"{listing['count']}." if listing["kind"] == "ol" else "•"
            else:
                self.list_bullet = "•"
            self._begin_block("li")
            return
        if tag in {"p", "h1", "h2", "h3", "h4", "h5", "h6"}:
            if sink is None:
                self._begin_block("quote" if self.quote_depth else tag)
            return
        sink = self._sink()
        if sink is None:
            return
        if tag in {"b", "strong"}:
            sink.append("<b>")
        elif tag in {"i", "em"}:
            sink.append("<i>")
        elif tag == "code":
            sink.append('<font name="Potrohitel-Mono" backColor="#f4f6f8" color="#263746">')
        elif tag == "a":
            href = attributes.get("href")
            if href:
                sink.append(f"<a href={quoteattr(href)}>")
        elif tag == "br":
            sink.append("<br/>")
        elif tag == "img":
            if self.cell is not None:
                alt = attributes.get("alt") or ""
                self.cell.append(escape(alt))
            else:
                self._emit_block()
                self._append_image(attributes)

    def handle_endtag(self, tag: str) -> None:
        if tag == "pre" and self.pre_text is not None:
            raw = "".join(self.pre_text).strip("\n")
            language = self.pre_language
            self.pre_text = None
            self.pre_language = ""
            if raw:
                self._append_code_block(raw, language)
            return
        if self.pre_text is not None:
            return
        if tag in {"td", "th"} and self.cell is not None:
            if self.row is not None:
                style = self.styles["cell_header"] if self.cell_is_header else self.styles["cell"]
                markup = "".join(self.cell).strip() or " "
                self.row.append(Paragraph(markup, style))
            self.cell = None
            return
        if tag == "tr" and self.row is not None:
            if self.rows is not None and self.row:
                self.rows.append(self.row)
            self.row = None
            return
        if tag == "table" and self.rows is not None:
            rows = self.rows
            self.rows = None
            if rows:
                column_count = max(len(row) for row in rows)
                normalized = [row + [Paragraph(" ", self.styles["cell"])] * (column_count - len(row)) for row in rows]
                table = Table(normalized, colWidths=[self.max_width / column_count] * column_count, repeatRows=1)
                table.setStyle(TableStyle([
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d7e0e7")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef4f7")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]))
                self.flowables.extend([table, Spacer(1, 8)])
            return
        sink = self._sink()
        if sink is not None:
            if tag in {"b", "strong"}:
                sink.append("</b>")
            elif tag in {"i", "em"}:
                sink.append("</i>")
            elif tag == "code":
                sink.append("</font>")
            elif tag == "a":
                sink.append("</a>")
        if tag in {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li"}:
            if self.block_kind is not None and not self.quote_depth:
                self._emit_block()
        elif tag == "blockquote":
            self.quote_depth = max(0, self.quote_depth - 1)
            if self.quote_depth == 0:
                self._emit_block()
        elif tag in {"ul", "ol"} and self.lists:
            self.lists.pop()
        elif tag == "hr":
            self._emit_block()
            self.flowables.extend([HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#d6e4ec")), Spacer(1, 6)])

    def handle_data(self, data: str) -> None:
        sink = self._sink()
        if sink is None:
            return
        if self.pre_text is not None:
            sink.append(data)
        else:
            parts = _INLINE_MATH_MARKER.split(data)
            markers = _INLINE_MATH_MARKER.findall(data)
            for index, part in enumerate(parts):
                if part:
                    sink.append(escape(part))
                if index < len(markers):
                    expression = self.inline_math.get(markers[index])
                    if expression is None:
                        sink.append(escape(markers[index]))
                    else:
                        sink.append(
                            f'<font name="Potrohitel-Italic" color="#24536f">'
                            f'{_latex_to_markup(expression)}</font>'
                        )

    def _append_math_block(self, expression: str) -> None:
        markup = _latex_to_markup(expression)
        formula = Paragraph(markup or " ", self.styles["math_display"])
        panel = Table([[formula]], colWidths=[self.max_width], hAlign="LEFT")
        panel.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f2f7fa")),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d7e5ed")),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ]))
        self.flowables.extend([panel, Spacer(1, 8)])

    def _append_code_block(self, raw: str, language: str) -> None:
        try:
            from pygments import lex
            from pygments.lexers import TextLexer, get_lexer_by_name
            from pygments.token import Comment, Keyword, Name, Number, Operator, String

            try:
                lexer = get_lexer_by_name(language, stripnl=False, ensurenl=False) if language else TextLexer()
            except Exception:
                lexer = TextLexer()

            def token_color(token: object) -> str:
                if token in Comment:
                    return "#718096"
                if token in Keyword:
                    return "#805ad5"
                if token in String:
                    return "#2f855a"
                if token in Number:
                    return "#c05621"
                if token in Name.Function:
                    return "#2b6cb0"
                if token in Name.Class:
                    return "#0f766e"
                if token in Name.Builtin:
                    return "#b83280"
                if token in Operator:
                    return "#4a5568"
                return "#1f2937"

            lines: list[list[str]] = [[]]
            for token, value in lex(raw, lexer):
                color = token_color(token)
                pieces = value.split("\n")
                for index, piece in enumerate(pieces):
                    if piece:
                        safe = escape(piece).replace("\t", "\u00a0\u00a0\u00a0\u00a0").replace(" ", "\u00a0")
                        lines[-1].append(f'<font color="{color}">{safe}</font>')
                    if index < len(pieces) - 1:
                        lines.append([])
            if raw.endswith("\n") and len(lines) > 1 and not lines[-1]:
                lines.pop()
            rows = [[Paragraph("".join(line) or "&#160;", self.styles["code"])] for line in lines]
            code_table = Table(rows, colWidths=[self.max_width], hAlign="LEFT", splitByRow=1)
            code_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4f6f8")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#dce3e8")),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ]))
            self.flowables.extend([code_table, Spacer(1, 7)])
        except ImportError:
            lines = []
            for line in raw.splitlines():
                lines.extend(textwrap.wrap(line, width=105, subsequent_indent="    ") or [""])
            self.flowables.extend([
                Preformatted("\n".join(lines), self.styles["code"], maxLineLength=105),
                Spacer(1, 3),
            ])

    def _append_image(self, attributes: dict[str, str | None]) -> None:
        source = attributes.get("src")
        if not source:
            return
        source = html.unescape(source).replace("\\", "/")
        image_path = (self.root / source).resolve()
        try:
            display_path = image_path.relative_to(self.root.resolve()).as_posix()
        except ValueError:
            display_path = source
        alt = attributes.get("alt") or "Иллюстрация"
        if not image_path.is_file():
            caption = f"{escape(alt)}<br/>Файл: <font name=\"Potrohitel-Mono\">{escape(display_path)}</font> (не найден)"
            self.flowables.append(Paragraph(caption, self.styles["image_caption"]))
            return
        image = Image(str(image_path))
        scale = min(self.max_width / image.imageWidth, 220 * mm / image.imageHeight, 1)
        image.drawWidth = image.imageWidth * scale
        image.drawHeight = image.imageHeight * scale
        image.hAlign = "LEFT"
        caption = f"{escape(alt)}<br/>Файл: <font name=\"Potrohitel-Mono\">{escape(display_path)}</font>"
        self.flowables.extend([
            image,
            Spacer(1, 3),
            Paragraph(caption, self.styles["image_caption"]),
            Spacer(1, 4),
        ])


def _page_footer(canvas, document) -> None:
    canvas.saveState()
    canvas.setFont("Potrohitel", 8)
    canvas.setFillColor(colors.HexColor("#64748b"))
    canvas.drawRightString(A4[0] - document.rightMargin, 10 * mm, str(document.page))
    canvas.restoreState()


def create_pdf(markdown_text: str, output_path: Path, title: str, source_url: str, root: Path) -> None:
    """Render Markdown notes to an A4 PDF with embedded Unicode fonts."""
    import markdown

    fonts = _register_fonts()
    styles = _styles(fonts)
    prepared_text, inline_math, block_math = _prepare_markdown_math(markdown_text)
    html_text = markdown.markdown(prepared_text, extensions=["tables", "fenced_code", "toc"])
    document = SimpleDocTemplate(
        str(output_path), pagesize=A4, leftMargin=17 * mm, rightMargin=17 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm, title=title, author="YouTube Potroshitel",
    )
    document.subject = source_url
    parser = _MarkdownParser(root, styles, document.width, inline_math, block_math)
    parser.feed(html_text)
    parser.close()
    if not parser.flowables:
        raise RuntimeError("Конспект пуст — нечего экспортировать в PDF.")
    document.build(parser.flowables, onFirstPage=_page_footer, onLaterPages=_page_footer)

