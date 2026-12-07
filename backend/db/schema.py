import logging

from backend.db.connection import db_connection

LOG = logging.getLogger(__name__)


SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS metadata (
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS champions (
        champ_id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        sprite_url TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ladder_players (
        puuid TEXT PRIMARY KEY,
        tier TEXT NOT NULL,
        last_synced_match_id TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS matches (
        match_id TEXT PRIMARY KEY,
        patch TEXT NOT NULL,

        blueside_win BOOLEAN,

        blueside_top_champ_id INTEGER,
        blueside_jungle_champ_id INTEGER,
        blueside_middle_champ_id INTEGER,
        blueside_bottom_champ_id INTEGER,
        blueside_support_champ_id INTEGER,

        redside_jungle_champ_id INTEGER,
        redside_top_champ_id INTEGER,
        redside_middle_champ_id INTEGER,
        redside_bottom_champ_id INTEGER,
        redside_support_champ_id INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS champion_role_stats (
        champ_id INTEGER,
        role TEXT,
        patch TEXT,
        wins INTEGER DEFAULT 0,
        games INTEGER DEFAULT 0,
        PRIMARY KEY (champ_id, role, patch)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS champion_relationships (
        champ_id INTEGER,
        other_champ_id INTEGER,
        patch TEXT,
        wins_as_ally INTEGER DEFAULT 0,
        games_as_ally INTEGER DEFAULT 0,
        wins_as_opponent INTEGER DEFAULT 0,
        games_as_opponent INTEGER DEFAULT 0,
        PRIMARY KEY (champ_id, other_champ_id, patch)
    )
    """,
    # champ_ids[i] is the champion behind input index i of the onnx model
    """
    CREATE TABLE IF NOT EXISTS models (
        trained_at TIMESTAMPTZ PRIMARY KEY DEFAULT now(),
        onnx BYTEA NOT NULL,
        champ_ids INTEGER[] NOT NULL,
        metrics JSONB NOT NULL
    )
    """,
)


def initialize_database() -> None:
    with db_connection() as conn:
        cursor = conn.cursor()
        for statement in SCHEMA_STATEMENTS:
            cursor.execute(statement)
    LOG.info("Database schema initialized")
