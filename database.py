from __future__ import annotations

import json
import os
import secrets
import string
from typing import Any, Optional

import aiosqlite

try:
    import asyncpg
except ImportError:  # pragma: no cover - optional for local SQLite-only runs
    asyncpg = None  # type: ignore[assignment]


def generate_share_code(length: int = 8) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _to_pg_placeholders(sql: str) -> str:
    """Convert SQLite '?' placeholders to PostgreSQL '$1, $2, ...'."""
    parts = sql.split("?")
    if len(parts) == 1:
        return sql
    out = [parts[0]]
    for idx, part in enumerate(parts[1:], start=1):
        out.append(f"${idx}{part}")
    return "".join(out)


class Database:
    """Unified async database layer supporting SQLite (local) and PostgreSQL (Neon/Render)."""

    def __init__(self, path: str, database_url: str = "") -> None:
        self.path = path
        self.database_url = database_url.strip()
        self.is_postgres = self.database_url.startswith(("postgres://", "postgresql://"))
        self._conn: Optional[aiosqlite.Connection] = None
        self._pool: Optional[Any] = None

    async def connect(self) -> None:
        if self.is_postgres:
            if asyncpg is None:
                raise RuntimeError("asyncpg is required when DATABASE_URL is set.")
            self._pool = await asyncpg.create_pool(
                dsn=self.database_url,
                min_size=1,
                max_size=5,
            )
            await self._init_schema_pg()
            return

        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON;")
        await self._conn.execute("PRAGMA journal_mode = WAL;")
        await self._init_schema_sqlite()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("SQLite database is not connected")
        return self._conn

    @property
    def pool(self) -> Any:
        if self._pool is None:
            raise RuntimeError("PostgreSQL pool is not connected")
        return self._pool

    async def _fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> Optional[dict[str, Any]]:
        if self.is_postgres:
            async with self.pool.acquire() as con:
                row = await con.fetchrow(_to_pg_placeholders(sql), *params)
                return dict(row) if row else None
        async with self.conn.execute(sql, params) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def _fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if self.is_postgres:
            async with self.pool.acquire() as con:
                rows = await con.fetch(_to_pg_placeholders(sql), *params)
                return [dict(r) for r in rows]
        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    async def _fetchval(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        if self.is_postgres:
            async with self.pool.acquire() as con:
                return await con.fetchval(_to_pg_placeholders(sql), *params)
        async with self.conn.execute(sql, params) as cur:
            row = await cur.fetchone()
            return row[0] if row else None

    async def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        if self.is_postgres:
            async with self.pool.acquire() as con:
                await con.execute(_to_pg_placeholders(sql), *params)
            return
        await self.conn.execute(sql, params)
        await self.conn.commit()

    async def _init_schema_sqlite(self) -> None:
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

    async def _init_schema_pg(self) -> None:
        async with self.pool.acquire() as con:
            await con.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id     BIGINT PRIMARY KEY,
                    username    TEXT,
                    full_name   TEXT,
                    created_at  TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS quizzes (
                    id                      SERIAL PRIMARY KEY,
                    share_code              TEXT UNIQUE NOT NULL,
                    creator_id              BIGINT NOT NULL,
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
                    created_at              TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS questions (
                    id              SERIAL PRIMARY KEY,
                    quiz_id         INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
                    order_index     INTEGER NOT NULL,
                    text            TEXT NOT NULL,
                    options_json    TEXT NOT NULL,
                    correct_indices TEXT NOT NULL,
                    explanation     TEXT DEFAULT '',
                    pre_text        TEXT DEFAULT '',
                    pre_media_type  TEXT DEFAULT '',
                    pre_media_id    TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS quiz_runs (
                    id              SERIAL PRIMARY KEY,
                    quiz_id         INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
                    chat_id         BIGINT NOT NULL,
                    started_by      BIGINT NOT NULL,
                    is_group        INTEGER DEFAULT 0,
                    total_questions INTEGER NOT NULL,
                    part_index      INTEGER DEFAULT 0,
                    status          TEXT DEFAULT 'active',
                    started_at      DOUBLE PRECISION NOT NULL,
                    finished_at     DOUBLE PRECISION
                );

                CREATE TABLE IF NOT EXISTS run_results (
                    id              SERIAL PRIMARY KEY,
                    run_id          INTEGER NOT NULL REFERENCES quiz_runs(id) ON DELETE CASCADE,
                    quiz_id         INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
                    user_id         BIGINT NOT NULL,
                    full_name       TEXT NOT NULL,
                    username        TEXT,
                    correct_count   INTEGER DEFAULT 0,
                    answered_count  INTEGER DEFAULT 0,
                    total_questions INTEGER NOT NULL,
                    part_index      INTEGER DEFAULT 0,
                    total_time_sec  DOUBLE PRECISION DEFAULT 0.0,
                    created_at      TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (run_id, user_id)
                );
                """
            )

    # -------------------- Users --------------------

    async def upsert_user(self, user_id: int, full_name: str, username: Optional[str]) -> None:
        await self._execute(
            """
            INSERT INTO users (user_id, full_name, username)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                full_name = excluded.full_name,
                username = excluded.username
            """,
            (user_id, full_name, username or ""),
        )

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

        params = (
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
        )
        base_sql = """
            INSERT INTO quizzes (
                share_code, creator_id, title, description, time_limit,
                question_limit, chunk_size, shuffle_questions, shuffle_options,
                is_anonymous, allow_multiple_answers, allow_revote, mode, source_type
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        if self.is_postgres:
            quiz_id = await self._fetchval(f"{base_sql} RETURNING id", params)
        else:
            cursor = await self.conn.execute(base_sql, params)
            await self.conn.commit()
            quiz_id = cursor.lastrowid
        return await self.get_quiz_by_id(int(quiz_id))  # type: ignore[return-value]

    async def get_quiz_by_id(self, quiz_id: int) -> Optional[dict[str, Any]]:
        return await self._fetchone(
            """
            SELECT q.*,
                   (SELECT COUNT(*) FROM questions WHERE quiz_id = q.id) AS question_count
            FROM quizzes q
            WHERE q.id = ?
            """,
            (quiz_id,),
        )

    async def get_quiz_by_code(self, share_code: str) -> Optional[dict[str, Any]]:
        return await self._fetchone(
            """
            SELECT q.*,
                   (SELECT COUNT(*) FROM questions WHERE quiz_id = q.id) AS question_count
            FROM quizzes q
            WHERE q.share_code = ?
            """,
            (share_code,),
        )

    async def list_user_quizzes(self, user_id: int, limit: int = 30) -> list[dict[str, Any]]:
        return await self._fetchall(
            """
            SELECT q.*,
                   (SELECT COUNT(*) FROM questions WHERE quiz_id = q.id) AS question_count
            FROM quizzes q
            WHERE q.creator_id = ?
            ORDER BY q.created_at DESC, q.id DESC
            LIMIT ?
            """,
            (user_id, limit),
        )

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
        await self._execute(
            f"UPDATE quizzes SET {field} = ? WHERE id = ?",
            (value, quiz_id),
        )

    async def delete_quiz(self, quiz_id: int, creator_id: int) -> bool:
        sql = "DELETE FROM quizzes WHERE id = ? AND creator_id = ?"
        if self.is_postgres:
            async with self.pool.acquire() as con:
                status = await con.execute(_to_pg_placeholders(sql), quiz_id, creator_id)
                return int(status.split()[-1]) > 0
        cur = await self.conn.execute(sql, (quiz_id, creator_id))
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
        max_idx = await self._fetchval(
            "SELECT COALESCE(MAX(order_index), 0) FROM questions WHERE quiz_id = ?",
            (quiz_id,),
        )
        next_idx = int(max_idx or 0) + 1
        params = (
            quiz_id,
            next_idx,
            text.strip(),
            json.dumps(options, ensure_ascii=False),
            json.dumps(sorted(set(correct_indices))),
            explanation.strip(),
            pre_text.strip(),
            pre_media_type,
            pre_media_id,
        )
        base_sql = """
            INSERT INTO questions (
                quiz_id, order_index, text, options_json, correct_indices,
                explanation, pre_text, pre_media_type, pre_media_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        if self.is_postgres:
            q_id = await self._fetchval(f"{base_sql} RETURNING id", params)
            return int(q_id)
        cursor = await self.conn.execute(base_sql, params)
        await self.conn.commit()
        return int(cursor.lastrowid)  # type: ignore[arg-type]

    async def add_questions_bulk(self, quiz_id: int, items: list[dict[str, Any]]) -> int:
        max_idx = await self._fetchval(
            "SELECT COALESCE(MAX(order_index), 0) FROM questions WHERE quiz_id = ?",
            (quiz_id,),
        )
        start_idx = int(max_idx or 0)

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

        sql = """
            INSERT INTO questions (
                quiz_id, order_index, text, options_json, correct_indices,
                explanation, pre_text, pre_media_type, pre_media_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        if self.is_postgres:
            async with self.pool.acquire() as con:
                await con.executemany(_to_pg_placeholders(sql), rows)
        else:
            await self.conn.executemany(sql, rows)
            await self.conn.commit()
        return len(rows)

    async def get_questions(self, quiz_id: int) -> list[dict[str, Any]]:
        rows = await self._fetchall(
            """
            SELECT * FROM questions
            WHERE quiz_id = ?
            ORDER BY order_index ASC, id ASC
            """,
            (quiz_id,),
        )
        result: list[dict[str, Any]] = []
        for d in rows:
            d["options"] = json.loads(d.pop("options_json"))
            d["correct_indices"] = json.loads(d["correct_indices"])
            result.append(d)
        return result

    async def count_questions(self, quiz_id: int) -> int:
        val = await self._fetchval(
            "SELECT COUNT(*) FROM questions WHERE quiz_id = ?",
            (quiz_id,),
        )
        return int(val or 0)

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
        params = (
            quiz_id,
            chat_id,
            started_by,
            int(is_group),
            total_questions,
            int(part_index),
            started_at,
        )
        base_sql = """
            INSERT INTO quiz_runs (quiz_id, chat_id, started_by, is_group, total_questions, part_index, started_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        if self.is_postgres:
            run_id = await self._fetchval(f"{base_sql} RETURNING id", params)
            return int(run_id)
        cur = await self.conn.execute(base_sql, params)
        await self.conn.commit()
        return int(cur.lastrowid)  # type: ignore[arg-type]

    async def finish_run(self, run_id: int, finished_at: float, status: str = "finished") -> None:
        await self._execute(
            "UPDATE quiz_runs SET status = ?, finished_at = ? WHERE id = ?",
            (status, finished_at, run_id),
        )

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
        await self._execute(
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

    async def get_run_leaderboard(self, run_id: int, limit: int = 20) -> list[dict[str, Any]]:
        return await self._fetchall(
            """
            SELECT user_id, full_name, username, correct_count, answered_count,
                   total_questions, total_time_sec
            FROM run_results
            WHERE run_id = ?
            ORDER BY correct_count DESC, total_time_sec ASC, answered_count DESC
            LIMIT ?
            """,
            (run_id, limit),
        )

    async def get_quiz_leaderboard(
        self,
        quiz_id: int,
        limit: int = 15,
        part_index: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """Each user's best attempt on the given quiz (or specific part when part_index is set)."""
        if self.is_postgres:
            part_filter = "AND part_index = ?" if part_index is not None else ""
            params: tuple[Any, ...] = (
                (quiz_id, int(part_index), limit) if part_index is not None else (quiz_id, limit)
            )
            sql = f"""
                SELECT user_id, full_name, username, correct_count,
                       total_questions, total_time_sec, created_at
                FROM (
                    SELECT user_id, full_name, username, correct_count,
                           total_questions, total_time_sec, created_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY user_id
                               ORDER BY (correct_count * 1.0 / GREATEST(total_questions, 1)) DESC,
                                        correct_count DESC,
                                        total_time_sec ASC
                           ) AS rn
                    FROM run_results
                    WHERE quiz_id = ? {part_filter}
                ) ranked
                WHERE rn = 1
                ORDER BY (correct_count * 1.0 / GREATEST(total_questions, 1)) DESC,
                         correct_count DESC,
                         total_time_sec ASC
                LIMIT ?
            """
            return await self._fetchall(sql, params)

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

        return await self._fetchall(sql, params)

    async def get_quiz_stats(self, quiz_id: int) -> dict[str, Any]:
        row = await self._fetchone(
            """
            SELECT COUNT(DISTINCT run_id) AS total_runs,
                   COUNT(DISTINCT user_id) AS unique_players,
                   COUNT(*) AS total_attempts
            FROM run_results
            WHERE quiz_id = ?
            """,
            (quiz_id,),
        )
        return row or {"total_runs": 0, "unique_players": 0, "total_attempts": 0}
