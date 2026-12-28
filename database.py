from __future__ import annotations

import json
import os
import secrets
import string
from typing import Any, Optional

import aiosqlite


def generate_share_code(length: int = 8) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self._conn: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON;")
        await self._conn.execute("PRAGMA journal_mode = WAL;")
        await self._init_schema()

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def _init_schema(self) -> None:
        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id     INTEGER PRIMARY KEY,
                username    TEXT,
                full_name   TEXT,
                created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS quizzes (
                id                      INTEGER PRIMARY KEY AUTOINCREMENT,
                share_code              TEXT UNIQUE NOT NULL,
                creator_id              INTEGER NOT NULL,
                title                   TEXT NOT NULL,
                description             TEXT DEFAULT '',
                time_limit              INTEGER DEFAULT 30,
                question_limit          INTEGER DEFAULT 0,
                chunk_size              INTEGER DEFAULT 0,
                shuffle_questions       INTEGER DEFAULT 1,
                shuffle_options         INTEGER DEFAULT 1,
                is_anonymous            INTEGER DEFAULT 0,
                allow_multiple_answers  INTEGER DEFAULT 0,
                allow_revote            INTEGER DEFAULT 0,
                mode                    TEXT DEFAULT 'poll',
                source_type             TEXT DEFAULT 'manual',
                created_at              TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS questions (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                quiz_id         INTEGER NOT NULL,
                order_index     INTEGER NOT NULL,
                text            TEXT NOT NULL,
                options_json    TEXT NOT NULL,
                correct_indices TEXT NOT NULL,
                explanation     TEXT DEFAULT '',
                pre_text        TEXT DEFAULT '',
                pre_media_type  TEXT DEFAULT '',
                pre_media_id    TEXT DEFAULT '',
                FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS quiz_runs (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                quiz_id         INTEGER NOT NULL,
                chat_id         INTEGER NOT NULL,
                started_by      INTEGER NOT NULL,
                is_group        INTEGER DEFAULT 0,
                total_questions INTEGER NOT NULL,
                part_index      INTEGER DEFAULT 0,
                status          TEXT DEFAULT 'active',
                started_at      REAL NOT NULL,
                finished_at     REAL,
                FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS run_results (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id          INTEGER NOT NULL,
                quiz_id         INTEGER NOT NULL,
                user_id         INTEGER NOT NULL,
                full_name       TEXT NOT NULL,
                username        TEXT,
                correct_count   INTEGER DEFAULT 0,
                answered_count  INTEGER DEFAULT 0,
                total_questions INTEGER NOT NULL,
                part_index      INTEGER DEFAULT 0,
                total_time_sec  REAL DEFAULT 0.0,
                created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (run_id, user_id),
                FOREIGN KEY (run_id) REFERENCES quiz_runs(id) ON DELETE CASCADE,
                FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE
            );
            """
        )
        # Safe migrations for existing databases created before chunk/part support
        for stmt in (
            "ALTER TABLE quizzes ADD COLUMN chunk_size INTEGER DEFAULT 0;",
            "ALTER TABLE quiz_runs ADD COLUMN part_index INTEGER DEFAULT 0;",
            "ALTER TABLE run_results ADD COLUMN part_index INTEGER DEFAULT 0;",
        ):
            try:
                await self.conn.execute(stmt)
            except Exception:
                pass
        await self.conn.commit()

    # -------------------- Users --------------------

    async def upsert_user(self, user_id: int, full_name: str, username: Optional[str]) -> None:
        await self.conn.execute(
            """
            INSERT INTO users (user_id, full_name, username)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                full_name = excluded.full_name,
                username = excluded.username
            """,
            (user_id, full_name, username or ""),
        )
        await self.conn.commit()

    # -------------------- Quizzes --------------------

    async def create_quiz(
        self,
        creator_id: int,
        title: str,
        description: str = "",
        time_limit: int = 30,
        question_limit: int = 0,
        chunk_size: int = 0,
        shuffle_questions: bool = True,
        shuffle_options: bool = True,
        is_anonymous: bool = False,
        allow_multiple_answers: bool = False,
        allow_revote: bool = False,
        mode: str = "poll",
        source_type: str = "manual",
    ) -> dict[str, Any]:
        share_code = generate_share_code()
        while await self.get_quiz_by_code(share_code):
            share_code = generate_share_code()

        cursor = await self.conn.execute(
            """
            INSERT INTO quizzes (
                share_code, creator_id, title, description, time_limit,
                question_limit, chunk_size, shuffle_questions, shuffle_options,
                is_anonymous, allow_multiple_answers, allow_revote, mode, source_type
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                share_code,
                creator_id,
                title.strip(),
                description.strip(),
                int(time_limit),
                int(question_limit),
                int(chunk_size),
                int(bool(shuffle_questions)),
                int(bool(shuffle_options)),
                int(bool(is_anonymous)),
                int(bool(allow_multiple_answers)),
                int(bool(allow_revote)),
                mode,
                source_type,
            ),
        )
        await self.conn.commit()
        return await self.get_quiz_by_id(cursor.lastrowid)  # type: ignore[return-value]

    async def get_quiz_by_id(self, quiz_id: int) -> Optional[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT q.*,
                   (SELECT COUNT(*) FROM questions WHERE quiz_id = q.id) AS question_count
            FROM quizzes q
            WHERE q.id = ?
            """,
            (quiz_id,),
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def get_quiz_by_code(self, share_code: str) -> Optional[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT q.*,
                   (SELECT COUNT(*) FROM questions WHERE quiz_id = q.id) AS question_count
            FROM quizzes q
            WHERE q.share_code = ?
            """,
            (share_code,),
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def list_user_quizzes(self, user_id: int, limit: int = 30) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT q.*,
                   (SELECT COUNT(*) FROM questions WHERE quiz_id = q.id) AS question_count
            FROM quizzes q
            WHERE q.creator_id = ?
            ORDER BY q.created_at DESC, q.id DESC
            LIMIT ?
            """,
            (user_id, limit),
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    async def update_quiz_field(self, quiz_id: int, field: str, value: Any) -> None:
        allowed = {
            "title",
            "description",
            "time_limit",
            "question_limit",
            "chunk_size",
            "shuffle_questions",
            "shuffle_options",
            "is_anonymous",
            "allow_multiple_answers",
            "allow_revote",
            "mode",
        }
        if field not in allowed:
            raise ValueError(f"Unsupported quiz field: {field}")
        await self.conn.execute(
            f"UPDATE quizzes SET {field} = ? WHERE id = ?",
            (value, quiz_id),
        )
        await self.conn.commit()

    async def delete_quiz(self, quiz_id: int, creator_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM quizzes WHERE id = ? AND creator_id = ?",
            (quiz_id, creator_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # -------------------- Questions --------------------

    async def add_question(
        self,
        quiz_id: int,
        text: str,
        options: list[str],
        correct_indices: list[int],
        explanation: str = "",
        pre_text: str = "",
        pre_media_type: str = "",
        pre_media_id: str = "",
    ) -> int:
        async with self.conn.execute(
            "SELECT COALESCE(MAX(order_index), 0) FROM questions WHERE quiz_id = ?",
            (quiz_id,),
        ) as cur:
            row = await cur.fetchone()
            next_idx = int(row[0]) + 1 if row else 1

        cursor = await self.conn.execute(
            """
            INSERT INTO questions (
                quiz_id, order_index, text, options_json, correct_indices,
                explanation, pre_text, pre_media_type, pre_media_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                quiz_id,
                next_idx,
                text.strip(),
                json.dumps(options, ensure_ascii=False),
                json.dumps(sorted(set(correct_indices))),
                explanation.strip(),
                pre_text.strip(),
                pre_media_type,
                pre_media_id,
            ),
        )
        await self.conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]

    async def add_questions_bulk(self, quiz_id: int, items: list[dict[str, Any]]) -> int:
        async with self.conn.execute(
            "SELECT COALESCE(MAX(order_index), 0) FROM questions WHERE quiz_id = ?",
            (quiz_id,),
        ) as cur:
            row = await cur.fetchone()
            start_idx = int(row[0]) if row else 0

        rows = []
        for offset, item in enumerate(items, start=1):
            rows.append(
                (
                    quiz_id,
                    start_idx + offset,
                    item["text"].strip(),
                    json.dumps(item["options"], ensure_ascii=False),
                    json.dumps(sorted(set(item["correct_indices"]))),
                    item.get("explanation", "").strip(),
                    item.get("pre_text", "").strip(),
                    item.get("pre_media_type", ""),
                    item.get("pre_media_id", ""),
                )
            )

        await self.conn.executemany(
            """
            INSERT INTO questions (
                quiz_id, order_index, text, options_json, correct_indices,
                explanation, pre_text, pre_media_type, pre_media_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        await self.conn.commit()
        return len(rows)

    async def get_questions(self, quiz_id: int) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT * FROM questions
            WHERE quiz_id = ?
            ORDER BY order_index ASC, id ASC
            """,
            (quiz_id,),
        ) as cur:
            rows = await cur.fetchall()
        result: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["options"] = json.loads(d.pop("options_json"))
            d["correct_indices"] = json.loads(d["correct_indices"])
            result.append(d)
        return result

    async def count_questions(self, quiz_id: int) -> int:
        async with self.conn.execute(
            "SELECT COUNT(*) FROM questions WHERE quiz_id = ?",
            (quiz_id,),
        ) as cur:
            row = await cur.fetchone()
            return int(row[0]) if row else 0

    # -------------------- Runs & Leaderboard --------------------

    async def create_run(
        self,
        quiz_id: int,
        chat_id: int,
        started_by: int,
        is_group: bool,
        total_questions: int,
        started_at: float,
        part_index: int = 0,
    ) -> int:
        cur = await self.conn.execute(
            """
            INSERT INTO quiz_runs (quiz_id, chat_id, started_by, is_group, total_questions, part_index, started_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (quiz_id, chat_id, started_by, int(is_group), total_questions, int(part_index), started_at),
        )
        await self.conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    async def finish_run(self, run_id: int, finished_at: float, status: str = "finished") -> None:
        await self.conn.execute(
            "UPDATE quiz_runs SET status = ?, finished_at = ? WHERE id = ?",
            (status, finished_at, run_id),
        )
        await self.conn.commit()

    async def save_run_result(
        self,
        run_id: int,
        quiz_id: int,
        user_id: int,
        full_name: str,
        username: Optional[str],
        correct_count: int,
        answered_count: int,
        total_questions: int,
        total_time_sec: float,
        part_index: int = 0,
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO run_results (
                run_id, quiz_id, user_id, full_name, username,
                correct_count, answered_count, total_questions, part_index, total_time_sec
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, user_id) DO UPDATE SET
                full_name = excluded.full_name,
                username = excluded.username,
                correct_count = excluded.correct_count,
                answered_count = excluded.answered_count,
                total_questions = excluded.total_questions,
                part_index = excluded.part_index,
                total_time_sec = excluded.total_time_sec
            """,
            (
                run_id,
                quiz_id,
                user_id,
                full_name,
                username or "",
                correct_count,
                answered_count,
                total_questions,
                int(part_index),
                round(total_time_sec, 2),
            ),
        )
        await self.conn.commit()

    async def get_run_leaderboard(self, run_id: int, limit: int = 20) -> list[dict[str, Any]]:
        async with self.conn.execute(
            """
            SELECT user_id, full_name, username, correct_count, answered_count,
                   total_questions, total_time_sec
            FROM run_results
            WHERE run_id = ?
            ORDER BY correct_count DESC, total_time_sec ASC, answered_count DESC
            LIMIT ?
            """,
            (run_id, limit),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def get_quiz_leaderboard(
        self,
        quiz_id: int,
        limit: int = 15,
        part_index: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """Each user's best attempt on the given quiz (or specific part when part_index is set)."""
        if part_index is not None:
            sql = """
                SELECT r.user_id, r.full_name, r.username, r.correct_count,
                       r.total_questions, r.total_time_sec, r.created_at
                FROM run_results r
                INNER JOIN (
                    SELECT user_id,
                           MAX(correct_count * 1.0 / MAX(total_questions, 1)) AS best_ratio
                    FROM run_results
                    WHERE quiz_id = ? AND part_index = ?
                    GROUP BY user_id
                ) b ON r.user_id = b.user_id
                   AND (r.correct_count * 1.0 / MAX(r.total_questions, 1)) = b.best_ratio
                WHERE r.quiz_id = ? AND r.part_index = ?
                GROUP BY r.user_id
                ORDER BY (r.correct_count * 1.0 / MAX(r.total_questions, 1)) DESC,
                         r.correct_count DESC,
                         r.total_time_sec ASC
                LIMIT ?
            """
            params = (quiz_id, int(part_index), quiz_id, int(part_index), limit)
        else:
            sql = """
                SELECT r.user_id, r.full_name, r.username, r.correct_count,
                       r.total_questions, r.total_time_sec, r.created_at
                FROM run_results r
                INNER JOIN (
                    SELECT user_id,
                           MAX(correct_count * 1.0 / MAX(total_questions, 1)) AS best_ratio
                    FROM run_results
                    WHERE quiz_id = ?
                    GROUP BY user_id
                ) b ON r.user_id = b.user_id
                   AND (r.correct_count * 1.0 / MAX(r.total_questions, 1)) = b.best_ratio
                WHERE r.quiz_id = ?
                GROUP BY r.user_id
                ORDER BY (r.correct_count * 1.0 / MAX(r.total_questions, 1)) DESC,
                         r.correct_count DESC,
                         r.total_time_sec ASC
                LIMIT ?
            """
            params = (quiz_id, quiz_id, limit)

        async with self.conn.execute(sql, params) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def get_quiz_stats(self, quiz_id: int) -> dict[str, Any]:
        async with self.conn.execute(
            """
            SELECT COUNT(DISTINCT run_id) AS total_runs,
                   COUNT(DISTINCT user_id) AS unique_players,
                   COUNT(*) AS total_attempts
            FROM run_results
            WHERE quiz_id = ?
            """,
            (quiz_id,),
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else {"total_runs": 0, "unique_players": 0, "total_attempts": 0}
