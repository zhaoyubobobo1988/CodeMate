import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

InputMode = Literal["image", "text"]


@dataclass(frozen=True, slots=True)
class Screenshot:
    content: bytes
    media_type: str


@dataclass(frozen=True, slots=True)
class Turn:
    id: UUID
    context_id: UUID
    question: str | None
    prompt: str | None
    images: list[Screenshot]
    answer: str
    user_text: str
    source: str
    image_count: int


def compact_replies(history: list[Turn]) -> list[Turn]:
    """Opt-in retry only. Keep every user input, the latest program, and the latest reply."""
    blocks = re.compile(r"^ *(```|~~~)([^\n]*)\n.*?^ *\1 *$", re.M | re.S)
    program = next((t.id for t in reversed(history) if any(
        label.strip().lower() not in ("text", "input", "output", "plaintext")
        for _, label in blocks.findall(t.answer)
    )), None)
    return [t if t is history[-1] or t.id == program else
            replace(t, answer="〔本轮较早的回答已按用户要求省略〕") for t in history]


class SolutionResult(BaseModel):
    id: UUID
    context_id: UUID
    previous_id: UUID | None
    input_mode: InputMode
    problem_statement: str | None
    answer: str
    created_at: datetime
    screenshot_count: int


_SELECT_RESULT = """
    SELECT solutions.*, (
        SELECT COUNT(*) FROM screenshots WHERE solution_id = solutions.id
    ) AS screenshot_count
    FROM solutions
"""


class Archive:
    def __init__(self, database: Path) -> None:
        self.database = database

    def initialize(self) -> None:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS solutions (
                    id TEXT PRIMARY KEY,
                    context_id TEXT NOT NULL,
                    previous_id TEXT REFERENCES solutions(id),
                    input_mode TEXT NOT NULL,
                    problem_statement TEXT,
                    answer TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS solutions_created_at
                    ON solutions(created_at DESC, id DESC);
                CREATE TABLE IF NOT EXISTS followup_prompts (
                    solution_id TEXT PRIMARY KEY REFERENCES solutions(id),
                    prompt TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS turn_inputs (
                    solution_id TEXT PRIMARY KEY REFERENCES solutions(id),
                    user_text TEXT NOT NULL,
                    source TEXT NOT NULL,
                    image_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS screenshots (
                    solution_id TEXT NOT NULL REFERENCES solutions(id),
                    position INTEGER NOT NULL,
                    media_type TEXT NOT NULL,
                    content BLOB NOT NULL,
                    PRIMARY KEY (solution_id, position)
                );
            """)

    def save(self, result: SolutionResult, screenshots: list[Screenshot], prompt: str | None,
             *, user_text: str, source: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO solutions (
                    id, context_id, previous_id, input_mode,
                    problem_statement, answer, created_at
                ) VALUES (
                    :id, :context_id, :previous_id, :input_mode,
                    :problem_statement, :answer, :created_at
                )
                """,
                result.model_dump(mode="json"),
            )
            connection.execute(
                "INSERT INTO turn_inputs VALUES (?, ?, ?, ?)",
                (str(result.id), user_text, source, len(screenshots)),
            )
            if prompt:
                connection.execute(
                    "INSERT INTO followup_prompts (solution_id, prompt) VALUES (?, ?)",
                    (str(result.id), prompt),
                )
            connection.executemany(
                "INSERT INTO screenshots VALUES (?, ?, ?, ?)",
                (
                    (str(result.id), position, shot.media_type, shot.content)
                    for position, shot in enumerate(screenshots, start=1)
                ),
            )

    def history(self, solution_id: UUID) -> list[Turn]:
        """Walk parent links only. Other attempts can branch from the same answer."""
        turns = []
        current = str(solution_id)
        seen = set()
        with closing(self._connect()) as connection:
            while current:
                if current in seen:
                    return []
                seen.add(current)
                row = connection.execute(
                    """SELECT s.id, s.previous_id, s.context_id, s.answer, s.problem_statement,
                              s.input_mode, p.prompt, t.user_text, t.source, t.image_count
                       FROM solutions s JOIN turn_inputs t ON t.solution_id = s.id
                       LEFT JOIN followup_prompts p ON p.solution_id = s.id
                       WHERE s.id = ?""",
                    (current,),
                ).fetchone()
                if row is None or (turns and (str(turns[0].context_id) != row["context_id"]
                                              or turns[0].source != row["source"])):
                    return []
                images = []
                if row["input_mode"] == "image":
                    images = [
                        Screenshot(content=shot["content"], media_type=shot["media_type"])
                        for shot in connection.execute(
                            "SELECT content, media_type FROM screenshots WHERE solution_id = ? ORDER BY position",
                            (current,),
                        )
                    ]
                    if len(images) != row["image_count"]:
                        return []
                elif row["image_count"] and not row["problem_statement"]:
                    return []
                turns.append(Turn(UUID(row["id"]), UUID(row["context_id"]), row["problem_statement"],
                                  row["prompt"], images, row["answer"], row["user_text"],
                                  row["source"], row["image_count"]))
                current = row["previous_id"]
        return turns[::-1] if turns[-1].id == turns[0].context_id else []

    def get(self, solution_id: UUID) -> SolutionResult | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                _SELECT_RESULT + " WHERE id = ?", (str(solution_id),)
            ).fetchone()
        return SolutionResult.model_validate(dict(row)) if row is not None else None

    def recent(self, limit: int) -> list[SolutionResult]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                _SELECT_RESULT + " ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [SolutionResult.model_validate(dict(row)) for row in rows]

    def screenshot(self, solution_id: UUID, position: int) -> Screenshot | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT media_type, content FROM screenshots WHERE solution_id = ? AND position = ?",
                (str(solution_id), position),
            ).fetchone()
        if row is None:
            return None
        return Screenshot(content=row["content"], media_type=row["media_type"])

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection
