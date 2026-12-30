"""Read-only Markdown viewer for streamed answers, with plain source kept for follow-ups."""
import re
import sys
from functools import lru_cache

from pygments.lexers import get_lexer_by_name
from pygments.token import Comment, Keyword, Name, Number, String
from pygments.util import ClassNotFound
from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QImage, QPainter, QSyntaxHighlighter, QTextBlockFormat, QTextCharFormat,
    QTextCursor, QTextDocument, QTextFormat, QTextOption,
)
from PySide6.QtWidgets import QTextEdit

from .controls import icon
from .formulas import insert_formulas, split_formulas

CODE_FONTS = ["Menlo", "PingFang SC"] if sys.platform == "darwin" else ["Consolas", "Microsoft YaHei UI"]


def _fenced_code(markdown):
    """Keep raw tabs for copying and fence boundaries that Qt merges in adjacent blocks."""
    code = ""
    lengths = []
    for match in re.finditer(r"^ {0,3}(`{3,}|~{3,})([^\n]*)\n(.*?)^ {0,3}\1[ \t]*\r?$", markdown, re.M | re.S):
        language = match[2].strip().lower()
        if match[3]:
            lengths.append(match[3].count("\n"))
        if not code or language not in ("", "text", "plaintext", "input", "output"):
            code = match[3].removesuffix("\n").removesuffix("\r")
    return code, lengths


@lru_cache(maxsize=24)
def _lexer(language):
    try:
        return get_lexer_by_name(language)
    except ClassNotFound:
        return None


class CodeColors(QSyntaxHighlighter):
    dark = False
    colors = (
        (Comment, "#636363", "#bcbcbc"),
        (Keyword, "#75415e", "#efbfd9"),
        (String, "#216148", "#a9e0c4"),
        (Number, "#8b4e1d", "#efc899"),
        (Name.Function, "#50442a", "#eee0bc"),
        (Name.Builtin, "#50442a", "#eee0bc"),
        (Name.Class, "#50442a", "#eee0bc"),
    )

    def highlightBlock(self, text):
        language = self.currentBlock().blockFormat().stringProperty(QTextFormat.Property.BlockCodeLanguage)
        if not language:
            return
        lexer = _lexer(language.lower())
        if lexer is None:
            return
        pos = 0
        for _, kind, token in lexer.get_tokens_unprocessed(text):
            length = len(token.encode("utf-16-le")) // 2
            for group, light, dark in self.colors:
                if kind in group:
                    self.setFormat(pos, length, QColor(dark if self.dark else light))
                    break
            pos += length


class AnswerView(QTextEdit):
    rendered = Signal()

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setObjectName("answerEditor")
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(6)
        self.colors = CodeColors(self.document())
        self._formula_images = {}
        self._code_blocks = []
        self._marked_block = None
        self._first_answer = True
        self.source = ""
        self.code = ""
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.timeout.connect(lambda: self.render(streaming=True))

    def loadResource(self, resource_type, url):
        # Only images typeset in memory for this answer may be loaded.
        if resource_type == QTextDocument.ResourceType.ImageResource:
            return self._formula_images.get(url, QImage())
        return super().loadResource(resource_type, url)

    def createMimeDataFromSelection(self):
        data = super().createMimeDataFromSelection()
        if self._formula_images and "\ufffc" in data.text():
            # A copied formula must remain readable outside this document.
            fragment = QTextDocument()
            QTextCursor(fragment).insertFragment(self.textCursor().selection())
            cursor = fragment.find("\ufffc")
            while not cursor.isNull():
                fmt = cursor.charFormat()
                if fmt.isImageFormat() and fmt.toImageFormat().name().startswith("codemate-math:"):
                    cursor.insertText(fmt.property(QTextFormat.Property.ImageAltText), QTextCharFormat())
                cursor = fragment.find("\ufffc", cursor)
            data.setText(fragment.toPlainText())
            data.setHtml(fragment.toHtml())
        return data

    def clear(self):
        self.set_source("")

    def set_source(self, source):
        self._marked_block = None
        self._first_answer = not source
        self.source = source
        self.render()
        self.moveCursor(QTextCursor.MoveOperation.End)

    def append_chunk(self, text):
        self.source += text
        if not self._refresh.isActive():
            self._refresh.start(90)

    def render(self, *, streaming=False):
        self._refresh.stop()
        self._code_blocks.clear()
        self._formula_images.clear()
        bar = self.verticalScrollBar()
        offset = bar.value()
        follow = offset >= bar.maximum() - 2
        self.code = ""
        markdown, formulas = split_formulas(self.source, streaming)
        if not formulas and not re.search(r"(?m)^ *(?:#{1,6} |~~~|[-*] |\d+\. )|\*\*|`", self.source):
            self.setPlainText(markdown)
        else:
            opts = QTextDocument.MarkdownFeature
            self.document().setMarkdown(markdown, opts.MarkdownDialectGitHub | opts.MarkdownNoHTML)
            self.code, lengths = _fenced_code(self.source)
            self._style_blocks(lengths)
            if formulas:
                pixels = self.font().pixelSize()
                insert_formulas(self.document(), formulas, self._formula_images,
                                pixels if pixels > 0 else self.fontMetrics().height(), self.colors.dark)
        # Keep the introduction in view while the first solution streams in.
        if self._first_answer and self._code_blocks:
            follow = False
        bar.setValue(bar.maximum() if follow else offset)
        self.rendered.emit()

    def _style_blocks(self, lengths):
        self._number_font = QFont(CODE_FONTS[0])
        self._number_font.setPixelSize(max(10, self.font().pixelSize() - 2))
        digits = max(2, len(str(self.source.count("\n") + 1)))
        self._gutter = QFontMetrics(self._number_font).horizontalAdvance("0" * digits) + 16
        lengths = iter(lengths)
        cursor = QTextCursor(self.document())
        block = self.document().firstBlock()
        first = None
        cursor.beginEditBlock()
        while block.isValid():
            fmt = block.blockFormat()
            cursor.setPosition(block.position())
            if fmt.hasProperty(QTextFormat.Property.BlockCodeFence):
                if first is None:
                    first = block
                    last_number = block.blockNumber() + next(lengths, 0) - 1
                    fmt.setTopMargin(17)
                if (block.blockNumber() == last_number or
                        not block.next().blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence)):
                    self._code_blocks.append((first, block))
                    first = None
                    fmt.setBottomMargin(13)
                fmt.setNonBreakableLines(False)
                fmt.setLeftMargin(self._gutter + 9)
                fmt.setRightMargin(9)
                fmt.setLineHeight(112, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
                cursor.setBlockFormat(fmt)
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                char = QTextCharFormat()
                char.setFontFamilies(CODE_FONTS)
                cursor.mergeCharFormat(char)
            else:
                fmt.setLineHeight(132, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
                if fmt.headingLevel():
                    fmt.setTopMargin(13 if block.position() else 0)
                    fmt.setBottomMargin(6)
                    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                    heading = QTextCharFormat()
                    heading.setProperty(QTextFormat.Property.FontSizeAdjustment, int(fmt.headingLevel() <= 2))
                    cursor.mergeCharFormat(heading)
                cursor.setBlockFormat(fmt)
            block = block.next()
        cursor.endEditBlock()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            block = self.cursorForPosition(event.position().toPoint()).block()
            is_code = block.blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence)
            number = block.blockNumber()
            self._marked_block = number if is_code and number != self._marked_block else None
            self.viewport().update()
        super().mousePressEvent(event)

    def _paint_code(self, painter):
        view = self.viewport()
        dark = self.colors.dark
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self._number_font)
        divider = self._gutter + int(self.document().documentMargin())
        ink = QColor("#f6f6f6" if dark else "#202020")
        muted = QColor("#bcbcbc" if dark else "#686868")
        rule = QColor(ink)
        rule.setAlpha(50)
        mark = QColor(ink)
        mark.setAlpha(32 if dark else 22)
        visible = self.cursorForPosition(QPoint(0, 0)).blockNumber()
        for first, last in self._code_blocks:
            if last.blockNumber() < visible:
                continue
            top = self.cursorRect(QTextCursor(first)).top() - 8
            if top > view.height():
                break
            end = QTextCursor(last)
            end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            bottom = self.cursorRect(end).bottom() + 10
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 62 if dark else 14))
            painter.drawRoundedRect(0, top, view.width(), bottom - top, 9, 9)
            painter.fillRect(divider, top + 6, 1, bottom - top - 12, rule)
            block = self.document().findBlockByNumber(max(visible, first.blockNumber()))
            while block.isValid() and block.blockNumber() <= last.blockNumber():
                cursor = QTextCursor(block)
                line = self.cursorRect(cursor)
                if line.top() > view.height():
                    break
                marked = block.blockNumber() == self._marked_block
                if marked:
                    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                    height = self.cursorRect(cursor).bottom() - line.top() + 3
                    painter.fillRect(0, line.top() - 1, view.width(), height, mark)
                    painter.fillRect(divider, line.top() - 1, 2, height, ink)
                painter.setPen(ink if marked else muted)
                painter.drawText(QRect(0, line.top(), divider - 8, line.height()),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 str(block.blockNumber() - first.blockNumber() + 1))
                block = block.next()

    def paintEvent(self, event):
        view = self.viewport()
        if self.document().isEmpty() and self.placeholderText():
            with QPainter(view) as painter:
                area = view.rect()
                if area.height() > 145:
                    symbol = icon("M8 5 2 12l6 7M16 5l6 7-6 7M14 3l-4 18",
                                  "#cacaca" if self.colors.dark else "#858585")
                    symbol.paint(painter, QRect(area.center().x() - 18, area.center().y() - 40, 36, 36))
                    area.translate(0, 20)
                painter.setPen(QColor("#c7c7c7" if self.colors.dark else "#686868"))
                painter.drawText(area, Qt.AlignmentFlag.AlignCenter, self.placeholderText())
            return
        if self._code_blocks:
            with QPainter(view) as painter:
                self._paint_code(painter)
        super().paintEvent(event)
