import psycopg
from psycopg.types.json import Jsonb

from backend.db.connection import db_connection

# metadata queries
def get_metadata_value(key: str) -> str:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM metadata WHERE key = %s", (key,))
        row = cursor.fetchone()
        if not row:
            raise KeyError(f"Metadata key '{key}' not found")
        return row[0]


def update_metadata(key: str, value: str) -> None:
    with db_connection() as conn:
        conn.execute(
            """
            INSERT INTO metadata (key, value)
            VALUES (%s, %s)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = CURRENT_TIMESTAMP
            """,
            (key, value),
        )


def upsert_champions(conn: psycopg.Connection, rows: list[tuple[int, str, str]]) -> None:
    """rows: (champ_id, name, sprite_url)"""
    if not rows:
        return
    conn.cursor().executemany(
        """
        INSERT INTO champions (champ_id, name, sprite_url)
        VALUES (%s, %s, %s)
        ON CONFLICT (champ_id) DO UPDATE SET
            name = excluded.name,
            sprite_url = excluded.sprite_url
        """,
        rows,
    )


def champion_dictionary_from_db() -> dict[int, tuple[str, str]]:
    """Returns champ_id -> (name, sprite_url)."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT champ_id, name, sprite_url FROM champions")
        return {row[0]: (row[1], row[2]) for row in cursor.fetchall()}


def get_ladder_puuids() -> list[str]:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT puuid FROM ladder_players")
        return [row[0] for row in cursor.fetchall()]


def replace_ladder_players(players: list[tuple[str, str]]) -> None:
    """players: (puuid, tier)"""
    puuids = [puuid for puuid, _ in players]
    with db_connection() as conn:
        cursor = conn.cursor()
        # drop players who fell off the ladder; anyone still on it keeps their row
        # (and last_synced_match_id) via the upsert below instead of being recreated
        cursor.execute(
            "DELETE FROM ladder_players WHERE NOT (puuid = ANY(%s))",
            (puuids,),
        )

        cursor.executemany(
            """
            INSERT INTO ladder_players (puuid, tier)
            VALUES (%s, %s)
            ON CONFLICT (puuid) DO UPDATE SET tier = excluded.tier
            """,
            players,
        )


def get_last_synced_match_id(puuid: str) -> str | None:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT last_synced_match_id FROM ladder_players WHERE puuid = %s",
            (puuid,),
        )
        row = cursor.fetchone()
        return row[0] if row else None


def update_last_synced_match_id(conn: psycopg.Connection, puuid: str, match_id: str) -> None:
    conn.execute(
        "UPDATE ladder_players SET last_synced_match_id = %s WHERE puuid = %s",
        (match_id, puuid),
    )


def get_processed_match_ids(match_ids: list[str]) -> set[str]:
    if not match_ids:
        return set()
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT match_id FROM matches WHERE match_id = ANY(%s)",
            (match_ids,),
        )
        return {row[0] for row in cursor.fetchall()}


def delete_data_outside_patches(conn: psycopg.Connection, patches: list[str]) -> None:
    """Deletes matches and stats from every patch not in `patches`."""
    for table in ("matches", "champion_role_stats", "champion_relationships"):
        conn.execute(f"DELETE FROM {table} WHERE patch <> ALL(%s)", (patches,))


def insert_matches(conn: psycopg.Connection, rows: list[dict]) -> None:
    """rows: dicts with keys match_id, patch, blueside_win, and
    {blueside,redside}_{top,jungle,middle,bottom,support}_champ_id"""
    if not rows:
        return
    conn.cursor().executemany(
        """
        INSERT INTO matches (
            match_id, patch, blueside_win,
            blueside_top_champ_id, blueside_jungle_champ_id, blueside_middle_champ_id,
            blueside_bottom_champ_id, blueside_support_champ_id,
            redside_top_champ_id, redside_jungle_champ_id, redside_middle_champ_id,
            redside_bottom_champ_id, redside_support_champ_id
        )
        VALUES (
            %(match_id)s, %(patch)s, %(blueside_win)s,
            %(blueside_top_champ_id)s, %(blueside_jungle_champ_id)s, %(blueside_middle_champ_id)s,
            %(blueside_bottom_champ_id)s, %(blueside_support_champ_id)s,
            %(redside_top_champ_id)s, %(redside_jungle_champ_id)s, %(redside_middle_champ_id)s,
            %(redside_bottom_champ_id)s, %(redside_support_champ_id)s
        )
        ON CONFLICT (match_id) DO NOTHING
        """,
        rows,
    )


def upsert_champion_relationships(
    conn: psycopg.Connection,
    rows: list[tuple[int, int, str, int, int, int, int]],
) -> None:
    """rows: (champ_id, other_champ_id, patch, wins_as_ally, games_as_ally, wins_as_opponent, games_as_opponent)"""
    if not rows:
        return
    conn.cursor().executemany(
        """
        INSERT INTO champion_relationships (
            champ_id,
            other_champ_id,
            patch,
            wins_as_ally,
            games_as_ally,
            wins_as_opponent,
            games_as_opponent
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT(champ_id, other_champ_id, patch)
        DO UPDATE SET
            wins_as_ally = champion_relationships.wins_as_ally + excluded.wins_as_ally,
            games_as_ally = champion_relationships.games_as_ally + excluded.games_as_ally,
            wins_as_opponent = champion_relationships.wins_as_opponent + excluded.wins_as_opponent,
            games_as_opponent = champion_relationships.games_as_opponent + excluded.games_as_opponent
        """,
        rows,
    )


def upsert_champion_stats(
    conn: psycopg.Connection,
    rows: list[tuple[int, str, str, int, int]],
) -> None:
    """rows: (champ_id, role, patch, wins, games) — role is a raw Riot teamPosition token"""
    if not rows:
        return
    conn.cursor().executemany(
        """
        INSERT INTO champion_role_stats (champ_id, role, patch, wins, games)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT(champ_id, role, patch)
        DO UPDATE SET
            wins = champion_role_stats.wins + excluded.wins,
            games = champion_role_stats.games + excluded.games
        """,
        rows,
    )

# draft_service queries

def get_champion_roles(minimum_rolerate: float) -> dict[int, list[str]]:
    """Returns champ_id -> raw Riot role tokens the champion plays at least
    `minimum_rolerate` of its games in, across all retained patches."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT champ_id, role FROM (
                SELECT champ_id, role,
                    SUM(games)::float / SUM(SUM(games)) OVER (PARTITION BY champ_id) AS rolerate
                FROM champion_role_stats
                GROUP BY champ_id, role
            ) shares
            WHERE rolerate >= %s
            """,
            (minimum_rolerate,),
        )
        roles: dict[int, list[str]] = {}
        for champ_id, role in cursor.fetchall():
            roles.setdefault(champ_id, []).append(role)
        return roles


def get_candidate_champions(role: str, minimum_rolerate: float) -> list[int]:
    """Champions whose share of games played in `role` meets `minimum_rolerate`.
    `role` is a raw Riot token."""
    return [
        champ_id
        for champ_id, roles in get_champion_roles(minimum_rolerate).items()
        if role in roles
    ]


def get_winrates(champions: list[int], role: str) -> dict[int, float]:
    """Returns champ_id -> winrate in `role` for every champion in `champions` that has
    games played in that role. `role` is a raw Riot token. Champions absent from the
    result (not found, or 0 games in role) should be treated as a 0.5 baseline by the caller."""
    if not champions:
        return {}
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT champ_id, SUM(wins), SUM(games) FROM champion_role_stats "
            "WHERE role = %s AND champ_id = ANY(%s) "
            "GROUP BY champ_id",
            (role, champions),
        )
        return {
            row[0]: row[1] / row[2]
            for row in cursor.fetchall()
            if row[2] > 0
        }


def get_champion_relationships_bulk(
    champions: list[int], other_champions: list[int]
) -> dict[int, dict[int, dict]]:
    """Returns champ_id -> other_champ_id -> relationship stats, for every (champ_id, other_champ_id)
    pair in the cross product of `champions` and `other_champions` that has recorded games."""
    if not champions or not other_champions:
        return {}
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT champ_id, other_champ_id,
                SUM(wins_as_ally), SUM(games_as_ally),
                SUM(wins_as_opponent), SUM(games_as_opponent)
            FROM champion_relationships
            WHERE champ_id = ANY(%s)
            AND other_champ_id = ANY(%s)
            GROUP BY champ_id, other_champ_id
            """,
            (champions, other_champions),
        )
        relationships: dict[int, dict[int, dict]] = {}
        for row in cursor.fetchall():
            relationships.setdefault(row[0], {})[row[1]] = {
                "wins_as_ally": row[2],
                "games_as_ally": row[3],
                "wins_as_opponent": row[4],
                "games_as_opponent": row[5],
            }
        return relationships


def get_role_winrates() -> dict[tuple[int, str], tuple[int, int]]:
    """Returns (champ_id, role) -> (wins, games) summed across all retained patches.
    `role` is a raw Riot token."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT champ_id, role, SUM(wins), SUM(games) FROM champion_role_stats "
            "GROUP BY champ_id, role"
        )
        return {(row[0], row[1]): (row[2], row[3]) for row in cursor.fetchall()}


# model queries

def get_training_matches() -> list[tuple[str, bool, list[int], list[int]]]:
    """Returns (patch, blueside_win, blue champ_ids, red champ_ids) for every match with a
    complete draft. Ordered so that a seeded train/test split is reproducible."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT patch, blueside_win, blue, red FROM (
                SELECT match_id, patch, blueside_win,
                    ARRAY[
                        blueside_top_champ_id, blueside_jungle_champ_id, blueside_middle_champ_id,
                        blueside_bottom_champ_id, blueside_support_champ_id
                    ] AS blue,
                    ARRAY[
                        redside_top_champ_id, redside_jungle_champ_id, redside_middle_champ_id,
                        redside_bottom_champ_id, redside_support_champ_id
                    ] AS red
                FROM matches
            ) drafts
            WHERE blueside_win IS NOT NULL
            AND array_position(blue || red, NULL) IS NULL
            ORDER BY match_id
            """
        )
        return cursor.fetchall()


def insert_model(onnx: bytes, champ_ids: list[int], metrics: dict) -> None:
    """Stores a newly trained model and deletes all but the 10 newest."""
    with db_connection() as conn:
        conn.execute(
            "INSERT INTO models (onnx, champ_ids, metrics) VALUES (%s, %s, %s)",
            (onnx, champ_ids, Jsonb(metrics)),
        )
        conn.execute(
            """
            DELETE FROM models WHERE trained_at NOT IN (
                SELECT trained_at FROM models ORDER BY trained_at DESC LIMIT 10
            )
            """
        )


def get_latest_model() -> tuple[bytes, list[int]] | None:
    """Returns (onnx bytes, champ_ids in model input order), or None if no model is stored."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT onnx, champ_ids FROM models ORDER BY trained_at DESC LIMIT 1")
        return cursor.fetchone()
