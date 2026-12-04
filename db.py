"""All database access for the weeblist bot.

One SQLite file (weeblist.db) sits next to this script. Two tables:
  - entries: one row per (server, user, title) with the owner's /10 rating + note
  - votes:   one row per (entry, voter) holding +1 (upvote) or -1 (downvote)

Everything is scoped by guild_id so the same bot can serve several servers
without their lists bleeding into each other.
"""

from pathlib import Path
import aiosqlite

DB_PATH = Path(__file__).with_name("weeblist.db")


async def init():
    """Create tables if they don't exist yet. Safe to call on every startup."""
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("PRAGMA foreign_keys = ON")
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entries (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                title      TEXT    NOT NULL,
                rating     REAL    NOT NULL,
                note       TEXT,
                created_at TEXT    NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT,
                category   TEXT    NOT NULL DEFAULT 'manga',
                status     TEXT    NOT NULL DEFAULT 'running',
                genres     TEXT
            )
            """
        )
        # Migration for databases created before updated_at existed: add the
        # column and backfill it from created_at so sorting by "last updated"
        # works on old rows too.
        cols = [r[1] for r in await (await conn.execute("PRAGMA table_info(entries)")).fetchall()]
        if "updated_at" not in cols:
            await conn.execute("ALTER TABLE entries ADD COLUMN updated_at TEXT")
            await conn.execute("UPDATE entries SET updated_at = created_at WHERE updated_at IS NULL")
        # owner_name: a snapshot of the owner's display name, so /vote autocomplete
        # can label entries without needing the privileged members intent.
        if "owner_name" not in cols:
            await conn.execute("ALTER TABLE entries ADD COLUMN owner_name TEXT")
        # category: which list an entry belongs to (e.g. 'manga' vs 'screen').
        # Existing rows predate categories and are all manga, so default them.
        if "category" not in cols:
            await conn.execute(
                "ALTER TABLE entries ADD COLUMN category TEXT NOT NULL DEFAULT 'manga'"
            )
        # status: completed / running / hiatus / dropped. Old rows get 'running'.
        if "status" not in cols:
            await conn.execute(
                "ALTER TABLE entries ADD COLUMN status TEXT NOT NULL DEFAULT 'running'"
            )
        # genres: comma-separated tag list (presets + custom), NULL = none yet.
        if "genres" not in cols:
            await conn.execute("ALTER TABLE entries ADD COLUMN genres TEXT")
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS votes (
                entry_id INTEGER NOT NULL,
                voter_id INTEGER NOT NULL,
                value    INTEGER NOT NULL,
                PRIMARY KEY (entry_id, voter_id),
                FOREIGN KEY (entry_id) REFERENCES entries(id) ON DELETE CASCADE
            )
            """
        )
        await conn.commit()


def _split_genres(raw):
    return [g for g in (raw or "").split(",") if g]


def _join_genres(genres):
    return ",".join(genres) if genres else None


def _row_to_dict(row):
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "title": row["title"],
        "rating": row["rating"],
        "note": row["note"],
        "up": row["up"] if "up" in row.keys() else 0,
        "down": row["down"] if "down" in row.keys() else 0,
        "owner_name": row["owner_name"] if "owner_name" in row.keys() else None,
        "category": row["category"] if "category" in row.keys() else "manga",
        "status": row["status"] if "status" in row.keys() else "running",
        "genres": _split_genres(row["genres"] if "genres" in row.keys() else None),
        "created_at": row["created_at"] if "created_at" in row.keys() else None,
        # fall back to created_at for rows predating updated_at
        "updated_at": (row["updated_at"] if "updated_at" in row.keys() else None)
        or (row["created_at"] if "created_at" in row.keys() else None),
    }


# --- entries -------------------------------------------------------------

async def add_entry(guild_id, user_id, owner_name, category, title, rating, note):
    """Insert a new entry and return its new id."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute(
            "INSERT INTO entries "
            "(guild_id, user_id, owner_name, category, title, rating, note, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            (guild_id, user_id, owner_name, category, title, rating, note),
        )
        await conn.commit()
        return cur.lastrowid


async def refresh_owner_name(guild_id, user_id, name):
    """Stamp a user's current display name onto all of their entries. Cheap
    no-op when nothing changed, so it's fine to call on every interaction."""
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "UPDATE entries SET owner_name = ? "
            "WHERE guild_id = ? AND user_id = ? "
            "AND (owner_name IS NULL OR owner_name <> ?)",
            (name, guild_id, user_id, name),
        )
        await conn.commit()


async def get_entry(entry_id, guild_id):
    """Fetch one entry (with vote counts), scoped to a guild for safety."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            """
            SELECT e.*,
                   COALESCE(SUM(v.value = 1), 0)  AS up,
                   COALESCE(SUM(v.value = -1), 0) AS down
            FROM entries e
            LEFT JOIN votes v ON v.entry_id = e.id
            WHERE e.id = ? AND e.guild_id = ?
            GROUP BY e.id
            """,
            (entry_id, guild_id),
        )
        row = await cur.fetchone()
        return _row_to_dict(row) if row else None


async def search_entries(guild_id, category, query, limit=25):
    """Title search within one category — powers /vote autocomplete."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT * FROM entries WHERE guild_id = ? AND category = ? AND title LIKE ? "
            "ORDER BY title LIMIT ?",
            (guild_id, category, f"%{query}%", limit),
        )
        return [_row_to_dict(r) for r in await cur.fetchall()]


async def find_entry(guild_id, user_id, category, title):
    """Look up one of a user's entries in a category by title (case-insensitive)."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT * FROM entries "
            "WHERE guild_id = ? AND user_id = ? AND category = ? AND lower(title) = lower(?)",
            (guild_id, user_id, category, title),
        )
        row = await cur.fetchone()
        return _row_to_dict(row) if row else None


async def update_entry(entry_id, owner_name, title, rating, note):
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "UPDATE entries SET owner_name = ?, title = ?, rating = ?, note = ?, "
            "updated_at = datetime('now') WHERE id = ?",
            (owner_name, title, rating, note, entry_id),
        )
        await conn.commit()


async def set_status(entry_id, status):
    """Update an entry's reading/airing status tag."""
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "UPDATE entries SET status = ?, updated_at = datetime('now') WHERE id = ?",
            (status, entry_id),
        )
        await conn.commit()


async def set_genres(entry_id, genres):
    """Replace an entry's genre tags with the given list."""
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "UPDATE entries SET genres = ?, updated_at = datetime('now') WHERE id = ?",
            (_join_genres(genres), entry_id),
        )
        await conn.commit()


async def delete_entry(entry_id):
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("PRAGMA foreign_keys = ON")
        await conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
        await conn.commit()


async def get_user_entries(guild_id, user_id, category):
    """One user's list in a category, highest personal rating first."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            """
            SELECT e.*,
                   COALESCE(SUM(v.value = 1), 0)  AS up,
                   COALESCE(SUM(v.value = -1), 0) AS down
            FROM entries e
            LEFT JOIN votes v ON v.entry_id = e.id
            WHERE e.guild_id = ? AND e.user_id = ? AND e.category = ?
            GROUP BY e.id
            ORDER BY e.rating DESC, (up - down) DESC, e.title ASC
            """,
            (guild_id, user_id, category),
        )
        return [_row_to_dict(r) for r in await cur.fetchall()]


async def get_server_entries(guild_id, category):
    """Every entry in a category, highest community score first."""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            """
            SELECT e.*,
                   COALESCE(SUM(v.value = 1), 0)  AS up,
                   COALESCE(SUM(v.value = -1), 0) AS down
            FROM entries e
            LEFT JOIN votes v ON v.entry_id = e.id
            WHERE e.guild_id = ? AND e.category = ?
            GROUP BY e.id
            ORDER BY (up - down) DESC, e.rating DESC, e.title ASC
            """,
            (guild_id, category),
        )
        return [_row_to_dict(r) for r in await cur.fetchall()]


async def get_titles(guild_id, user_id, category, current):
    """Titles a user owns in a category that match `current` — for autocomplete."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute(
            "SELECT title FROM entries "
            "WHERE guild_id = ? AND user_id = ? AND category = ? AND title LIKE ? "
            "ORDER BY title LIMIT 25",
            (guild_id, user_id, category, f"%{current}%"),
        )
        return [r[0] for r in await cur.fetchall()]


# --- votes ---------------------------------------------------------------

async def vote_counts(entry_id):
    """Return (upvotes, downvotes) for an entry."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute(
            "SELECT COALESCE(SUM(value = 1), 0), COALESCE(SUM(value = -1), 0) "
            "FROM votes WHERE entry_id = ?",
            (entry_id,),
        )
        up, down = await cur.fetchone()
        return up, down


async def toggle_vote(entry_id, voter_id, value):
    """Apply a vote. Pressing the same direction again clears it; pressing the
    opposite direction flips it. One vote per person per entry."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute(
            "SELECT value FROM votes WHERE entry_id = ? AND voter_id = ?",
            (entry_id, voter_id),
        )
        row = await cur.fetchone()
        if row is None:
            await conn.execute(
                "INSERT INTO votes (entry_id, voter_id, value) VALUES (?, ?, ?)",
                (entry_id, voter_id, value),
            )
        elif row[0] == value:
            await conn.execute(
                "DELETE FROM votes WHERE entry_id = ? AND voter_id = ?",
                (entry_id, voter_id),
            )
        else:
            await conn.execute(
                "UPDATE votes SET value = ? WHERE entry_id = ? AND voter_id = ?",
                (value, entry_id, voter_id),
            )
        await conn.commit()
