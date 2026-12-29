"""Read-only Markdown viewer for streamed answers, with plain source kept for follow-ups."""
import re
from functools import lru_cache

from pygments.lexers import get_lexer_by_name
from pygments.token import Comment, Keyword, Name, Number, String
from pygments.util import ClassNotFound
from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QImage, QPainter, QSyntaxHighlighter, QTextBlockFormat, QTextCharFormat,
    QTextCursor, QTextDocument, QTextFormat, QTextOption,
)
from PySide6.QtWidgets import QTextEdit

from .controls import icon


def _solution_code(markdown):
    """Use source fences so tabs survive and adjacent sample output stays separate."""
    code = ""
    for match in re.finditer(r"^ {0,3}(`{3,}|~{3,})([^\n]*)\n(.*?)^ {0,3}\1[ \t]*\r?$", markdown, re.M | re.S):
        language = match[2].strip().lower()
        if not code or language not in ("", "text", "plaintext", "input", "output"):
            code = match[3].removesuffix("\n").removesuffix("\r")
    return code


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
        self._code_blocks = []
        self.source = ""
        self.code = ""
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.timeout.connect(self.render)

    def loadResource(self, resource_type, url):
        # A model answer must never load a local or remote image on the user's behalf.
        if resource_type == QTextDocument.ResourceType.ImageResource:
            return QImage()
        return super().loadResource(resource_type, url)

    def clear(self):
        self.set_source("")

    def set_source(self, source):
        self.source = source
        self.render()
        self.moveCursor(QTextCursor.MoveOperation.End)

    def append_chunk(self, text):
        self.source += text
        if not self._refresh.isActive():
            self._refresh.start(90)

    def render(self):
        self._refresh.stop()
        self._code_blocks.clear()
        bar = self.verticalScrollBar()
        offset = bar.value()
        follow = offset >= bar.maximum() - 2
        self.code = ""
        if not re.search(r"(?m)^ *(?:#{1,6} |~~~|[-*] |\d+\. )|\*\*|`", self.source):
            self.setPlainText(self.source)
        else:
            opts = QTextDocument.MarkdownFeature
            self.document().setMarkdown(self.source, opts.MarkdownDialectGitHub | opts.MarkdownNoHTML)
            self.code = _solution_code(self.source)
            self._style_blocks()
        bar.setValue(bar.maximum() if follow else offset)
        self.rendered.emit()

    def _style_blocks(self):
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
                    fmt.setTopMargin(17)
                if not block.next().blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence):
                    self._code_blocks.append((first, block))
                    first = None
                    fmt.setBottomMargin(13)
                fmt.setNonBreakableLines(False)
                fmt.setLeftMargin(9)
                fmt.setRightMargin(9)
                fmt.setLineHeight(112, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
                cursor.setBlockFormat(fmt)
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                char = QTextCharFormat()
                char.setFontFamilies(["Consolas", "Microsoft YaHei UI"])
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
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(0, 0, 0, 62 if self.colors.dark else 14))
                for first, last in self._code_blocks:
                    top = self.cursorRect(QTextCursor(first)).top() - 8
                    end = QTextCursor(last)
                    end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                    bottom = self.cursorRect(end).bottom() + 10
                    painter.drawRoundedRect(0, top, view.width(), bottom - top, 9, 9)
        super().paintEvent(event)
