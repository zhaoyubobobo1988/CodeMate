"""Typeset the math in model answers locally, leaving the original Markdown intact."""
import logging
import math
import re
from functools import lru_cache

import ziamath
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (
    QImage, QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor,
    QTextFormat, QTextImageFormat, QTextLength,
)
from PySide6.QtSvg import QSvgRenderer


# Qt's SVG reader drops glyphs referenced with SVG 2 <use href>.
ziamath.config.svg2 = False

# Match literal code first, including a fence that is still streaming in.
_TOKENS = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}(?P=fence)[ \t]*\r?$|\Z)"
    r"|(?P<ticks>`+)[^\n]*?(?P=ticks)"
    r"|(?<!\\)(?:\\\[.*?\\\]|\$\$.*?\$\$|\\\([^\n]*?\\\)"
    r"|(?<!\$)\$(?![\s$])[^$\n]+?(?<![\s\\])\$(?![\d$])"
    r"|(?P<unfinished>\\\[|\$\$|\\\()(?:(?!\n\s*\n).)*\Z)",
    re.MULTILINE | re.DOTALL,
)


def split_formulas(source, streaming=False):
    """Protect delimiters and operators from Markdown's escape and emphasis rules."""
    if "$" not in source and r"\(" not in source and r"\[" not in source:
        return source, {}
    formulas = {}

    def protect(match):
        token = match[0]
        if match["fence"] or match["ticks"]:
            return token
        if match["unfinished"]:
            return "…" if streaming else token
        display = token.startswith((r"\[", "$$"))
        n = 1 if token.startswith("$") and not display else 2
        marker = f"\ue000{len(formulas)}\ue001"
        formulas[marker] = (token[n:-n].strip(), display)
        return f"\n\n{marker}\n\n" if display else marker

    return _TOKENS.sub(protect, source), formulas


@lru_cache(maxsize=128)
def _formula_image(tex, display, pixels, dark):
    # Model output is untrusted. Only typeset expressions, never macro definitions.
    if not tex or len(tex) > 1024 or re.search(r"\\(?:def|newcommand|DeclareMathOperator)\b", tex):
        return None
    # STIX Two Math has no Chinese glyphs. Keep the readable source instead of empty boxes.
    if re.search(r"[\u3400-\u9fff]", tex):
        return None
    try:
        svg = ziamath.Latex(tex, size=pixels, inline=not display,
                            color="#f6f6f6" if dark else "#202020").svg()
    except Exception as exc:
        # The TeX parser raises several unrelated exceptions on malformed input.
        logging.getLogger(__name__).warning("公式无法排版，保留原文 (%s)", type(exc).__name__)
        return None
    renderer = QSvgRenderer(svg.encode())
    bounds = renderer.viewBoxF()
    if not (0 < bounds.width() <= 4096 and 0 < bounds.height() <= 512):
        return None
    image = QImage(math.ceil(bounds.width() * 2), math.ceil(bounds.height() * 2),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        renderer.render(painter)
    image.setDevicePixelRatio(2)
    return image


def insert_formulas(document, formulas, images, pixels, dark):
    batch = QTextCursor(document)
    batch.beginEditBlock()
    position = 0
    for marker, (tex, display) in formulas.items():
        cursor = document.find(marker, position)
        if cursor.isNull():
            continue
        if display:
            block = cursor.blockFormat()
            block.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            block.setLineHeight(100, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            block.setTopMargin(6)
            block.setBottomMargin(10)
            cursor.setBlockFormat(block)
        image = _formula_image(tex, display, pixels + (5 if display else 2), dark)
        if image is None:
            cursor.insertText(tex)
        else:
            url = QUrl(f"codemate-math:{image.cacheKey()}")
            images[url] = image
            fmt = QTextImageFormat()
            fmt.setName(url.toString())
            fmt.setMaximumWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
            fmt.setProperty(QTextFormat.Property.ImageAltText, tex)
            fmt.setToolTip(tex)
            fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
            cursor.insertImage(fmt)
        position = cursor.position()
    batch.endEditBlock()
