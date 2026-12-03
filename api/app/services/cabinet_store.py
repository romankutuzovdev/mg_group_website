"""SQLite store for cabinet users, deals, stages, media."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.models.cabinet import (
    LEGACY_STAGE_MAP,
    KIT_STAGE_KEYS,
    STAGE_KEYS,
    DealCreate,
    DealKind,
    DealMediaOut,
    DealOut,
    DealSpecs,
    DealStageOut,
    ClaimStatus,
    DealClaimOut,
    DealStatus,
    DealUpdate,
    DismantleCellOut,
    DismantleCellPatch,
    DismantleMapColumns,
    DismantleMapOut,
    DismantleMapSourceOut,
    DismantleMetaPatch,
    MediaKind,
    OriginPoint,
    OriginRegion,
    StageKey,
    StageStatus,
    StageUpdate,
    UserOut,
    origin_point_for_kind,
    stage_keys_for_kind,
    stage_label,
)
from app.services.cabinet_admin import is_admin_telegram
from app.services.dismantle_header import dismantle_header_lines
from app.services.dismantle_map_template import (
    load_dismantle_template_for_deal,
    map_variant_for_deal,
)
from app.services.passwords import (
    hash_password,
    normalize_phone,
    synthetic_telegram_id,
    verify_password,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dismantle_default_fields(item: dict[str, Any], enabled: bool) -> tuple[str, str, str]:
    if not enabled:
        return "", "", ""
    return tuple(str(item.get(key) or "") for key in ("defaultQty", "defaultPack", "defaultNote"))


def _due_date(value: str | None) -> str | None:
    """Empty string clears the deadline. None means 'leave unchanged' at the caller."""
    raw = (value or "").strip()
    if not raw:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        raise ValueError("Срок оплаты укажите как ГГГГ-ММ-ДД")
    return raw


class ClientManagerConflictError(ValueError):
    """The client's manager changed since the client list was loaded."""


class DismantleCopyConflictError(ValueError):
    """An existing or completed map must not be overwritten by a template."""


class CabinetStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._ready = False

    def _path(self) -> Path:
        return Path(get_settings().cabinet_db_path)

    def _uploads(self) -> Path:
        return Path(get_settings().cabinet_uploads_dir)

    def init(self) -> None:
        with self._lock:
            path = self._path()
            path.parent.mkdir(parents=True, exist_ok=True)
            self._uploads().mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(path) as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      telegram_id INTEGER NOT NULL UNIQUE,
                      username TEXT NOT NULL DEFAULT '',
                      first_name TEXT NOT NULL DEFAULT '',
                      last_name TEXT NOT NULL DEFAULT '',
                      photo_url TEXT NOT NULL DEFAULT '',
                      created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS deals (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      user_id INTEGER NOT NULL REFERENCES users(id),
                      title TEXT NOT NULL,
                      vin TEXT NOT NULL DEFAULT '',
                      lot_number TEXT NOT NULL DEFAULT '',
                      status TEXT NOT NULL DEFAULT 'active',
                      note TEXT NOT NULL DEFAULT '',
                      price REAL NOT NULL DEFAULT 0,
                      currency TEXT NOT NULL DEFAULT 'USD',
                      origin_region TEXT NOT NULL DEFAULT 'usa',
                      origin_point TEXT NOT NULL DEFAULT 'dismantle',
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS deal_stages (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      deal_id INTEGER NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
                      stage_key TEXT NOT NULL,
                      status TEXT NOT NULL DEFAULT 'pending',
                      note TEXT NOT NULL DEFAULT '',
                      updated_at TEXT,
                      UNIQUE(deal_id, stage_key)
                    );
                    CREATE TABLE IF NOT EXISTS deal_media (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      deal_id INTEGER NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
                      stage_key TEXT,
                      kind TEXT NOT NULL,
                      path TEXT NOT NULL,
                      filename TEXT NOT NULL DEFAULT '',
                      caption TEXT NOT NULL DEFAULT '',
                      created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS favorites (
                      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                      lot_id TEXT NOT NULL,
                      created_at TEXT NOT NULL,
                      PRIMARY KEY (user_id, lot_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_deals_user ON deals(user_id);
                    CREATE INDEX IF NOT EXISTS idx_media_deal ON deal_media(deal_id);
                    CREATE INDEX IF NOT EXISTS idx_favorites_user ON favorites(user_id);
                    """
                )
                self._migrate_schema(conn)
            self._ready = True

    def _migrate_schema(self, conn: sqlite3.Connection) -> None:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(deals)").fetchall()}
        if "dismantle_template_defaults" not in cols:
            # Existing maps retain even their implicit template quantities.
            # New deals explicitly opt out below; no historical cells are rewritten.
            conn.execute(
                "ALTER TABLE deals ADD COLUMN dismantle_template_defaults INTEGER NOT NULL DEFAULT 1"
            )
        if "car_status" not in cols:
            conn.execute("ALTER TABLE deals ADD COLUMN car_status TEXT NOT NULL DEFAULT ''")
        if "purchase_date" not in cols:
            conn.execute("ALTER TABLE deals ADD COLUMN purchase_date TEXT")
        media_cols = {r[1] for r in conn.execute("PRAGMA table_info(deal_media)").fetchall()}
        if "claim_id" not in media_cols:
            conn.execute("ALTER TABLE deal_media ADD COLUMN claim_id INTEGER")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS deal_claims (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              deal_id INTEGER NOT NULL,
              user_id INTEGER NOT NULL,
              text TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'open',
              created_at TEXT NOT NULL
            )
            """
        )
        if "origin_region" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN origin_region TEXT NOT NULL DEFAULT 'usa'"
            )
        if "origin_point" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN origin_point TEXT NOT NULL DEFAULT 'dismantle'"
            )
        if "dismantle_yard" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN dismantle_yard TEXT NOT NULL DEFAULT ''"
            )
        if "price" not in cols:
            conn.execute("ALTER TABLE deals ADD COLUMN price REAL NOT NULL DEFAULT 0")
        if "currency" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD'"
            )
        if "kind" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN kind TEXT NOT NULL DEFAULT 'kit'"
            )
            # Backfill from origin_point: port → whole car, dismantle → kit
            conn.execute(
                "UPDATE deals SET kind = 'car' WHERE origin_point = 'port'"
            )
            conn.execute(
                "UPDATE deals SET kind = 'kit' WHERE origin_point = 'dismantle' OR origin_point IS NULL OR origin_point = ''"
            )
        if "created_by_user_id" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN created_by_user_id INTEGER"
            )
        if "payment_stage1_paid" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN payment_stage1_paid INTEGER NOT NULL DEFAULT 0"
            )
        if "payment_stage1_at" not in cols:
            conn.execute("ALTER TABLE deals ADD COLUMN payment_stage1_at TEXT")
        if "payment_stage2_paid" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN payment_stage2_paid INTEGER NOT NULL DEFAULT 0"
            )
        if "payment_stage2_at" not in cols:
            conn.execute("ALTER TABLE deals ADD COLUMN payment_stage2_at TEXT")
        if "payment_stage1_due" not in cols:
            conn.execute("ALTER TABLE deals ADD COLUMN payment_stage1_due TEXT")
        if "payment_stage2_due" not in cols:
            conn.execute("ALTER TABLE deals ADD COLUMN payment_stage2_due TEXT")
        if "lot_url" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN lot_url TEXT NOT NULL DEFAULT ''"
            )
        if "tracking_url" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN tracking_url TEXT NOT NULL DEFAULT ''"
            )
        if "dismantle_photos_url" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN dismantle_photos_url TEXT NOT NULL DEFAULT ''"
            )
        if "specs_json" not in cols:
            conn.execute(
                "ALTER TABLE deals ADD COLUMN specs_json TEXT NOT NULL DEFAULT '{}'"
            )
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "is_manager" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN is_manager INTEGER NOT NULL DEFAULT 0"
            )
        if "phone" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''"
            )
        if "is_logist" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN is_logist INTEGER NOT NULL DEFAULT 0"
            )
        if "password_hash" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN password_hash TEXT NOT NULL DEFAULT ''"
            )
        if "manager_user_id" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN manager_user_id INTEGER"
            )
        if "consent_marketing" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN consent_marketing INTEGER NOT NULL DEFAULT 0"
            )
        if "consent_service" not in user_cols:
            conn.execute(
                "ALTER TABLE users ADD COLUMN consent_service INTEGER NOT NULL DEFAULT 0"
            )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_phone "
            "ON users(phone) WHERE phone != ''"
        )
        # Remap legacy stage keys
        for old, new in LEGACY_STAGE_MAP.items():
            conn.execute(
                "UPDATE deal_stages SET stage_key = ? WHERE stage_key = ?",
                (new, old),
            )
        # Ensure all current stages exist for every deal
        for row in conn.execute("SELECT id FROM deals").fetchall():
            self._ensure_stages(conn, int(row[0]))
        # Remap legacy stage_key on media
        for old, new in LEGACY_STAGE_MAP.items():
            conn.execute(
                "UPDATE deal_media SET stage_key = ? WHERE stage_key = ?",
                (new, old),
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS favorites (
              user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              lot_id TEXT NOT NULL,
              created_at TEXT NOT NULL,
              PRIMARY KEY (user_id, lot_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_favorites_user ON favorites(user_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS deal_dismantle_meta (
              deal_id INTEGER PRIMARY KEY REFERENCES deals(id) ON DELETE CASCADE,
              vehicle_label TEXT NOT NULL DEFAULT '',
              general_note TEXT NOT NULL DEFAULT '',
              updated_at TEXT,
              completed INTEGER NOT NULL DEFAULT 0,
              completed_at TEXT
            )
            """
        )
        # Migrate older meta tables
        meta_cols = {
            r[1] for r in conn.execute("PRAGMA table_info(deal_dismantle_meta)").fetchall()
        }
        if "completed" not in meta_cols:
            conn.execute(
                "ALTER TABLE deal_dismantle_meta ADD COLUMN completed INTEGER NOT NULL DEFAULT 0"
            )
        if "completed_at" not in meta_cols:
            conn.execute(
                "ALTER TABLE deal_dismantle_meta ADD COLUMN completed_at TEXT"
            )
        if "general_note" not in meta_cols:
            conn.execute(
                "ALTER TABLE deal_dismantle_meta ADD COLUMN general_note TEXT NOT NULL DEFAULT ''"
            )
        if "yard_code" not in meta_cols:
            conn.execute(
                "ALTER TABLE deal_dismantle_meta ADD COLUMN yard_code TEXT NOT NULL DEFAULT ''"
            )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS deal_dismantle_cells (
              deal_id INTEGER NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
              item_key TEXT NOT NULL,
              qty TEXT NOT NULL DEFAULT '',
              packing TEXT NOT NULL DEFAULT '',
              note TEXT NOT NULL DEFAULT '',
              updated_at TEXT,
              PRIMARY KEY (deal_id, item_key)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_dismantle_deal ON deal_dismantle_cells(deal_id)"
        )
        conn.commit()

    def _conn(self) -> sqlite3.Connection:
        if not self._ready:
            self.init()
        conn = sqlite3.connect(str(self._path()), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            pass
        return conn

    def _user_from_row(self, row: sqlite3.Row) -> UserOut:
        tid = int(row["telegram_id"])
        keys = row.keys()
        is_manager = bool(int(row["is_manager"] or 0)) if "is_manager" in keys else False
        is_logist = bool(int(row["is_logist"] or 0)) if "is_logist" in keys else False
        phone = str(row["phone"] or "") if "phone" in keys else ""
        manager_user_id = 0
        if "manager_user_id" in keys and row["manager_user_id"]:
            manager_user_id = int(row["manager_user_id"])
        consent_marketing = False
        consent_service = False
        if "consent_marketing" in keys:
            consent_marketing = bool(int(row["consent_marketing"] or 0))
        if "consent_service" in keys:
            consent_service = bool(int(row["consent_service"] or 0))
        return UserOut(
            id=int(row["id"]),
            telegram_id=tid,
            username=row["username"] or "",
            first_name=row["first_name"] or "",
            last_name=row["last_name"] or "",
            photo_url=row["photo_url"] or "",
            phone=phone,
            is_admin=is_admin_telegram(tid),
            is_manager=is_manager,
            is_logist=is_logist,
            manager_user_id=manager_user_id,
            consent_marketing=consent_marketing,
            consent_service=consent_service,
            created_at=row["created_at"] or "",
        )

    def upsert_user_from_telegram(self, data: dict[str, Any]) -> UserOut:
        with self._lock:
            now = _now()
            with self._conn() as conn:
                existing = conn.execute(
                    "SELECT * FROM users WHERE telegram_id = ?",
                    (int(data["telegram_id"]),),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE users
                        SET username=?, first_name=?, last_name=?, photo_url=?
                        WHERE telegram_id=?
                        """,
                        (
                            data.get("username") or "",
                            data.get("first_name") or "",
                            data.get("last_name") or "",
                            data.get("photo_url") or "",
                            int(data["telegram_id"]),
                        ),
                    )
                    conn.commit()
                    row = conn.execute(
                        "SELECT * FROM users WHERE telegram_id = ?",
                        (int(data["telegram_id"]),),
                    ).fetchone()
                    return self._user_from_row(row)

                cur = conn.execute(
                    """
                    INSERT INTO users (telegram_id, username, first_name, last_name, photo_url, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(data["telegram_id"]),
                        data.get("username") or "",
                        data.get("first_name") or "",
                        data.get("last_name") or "",
                        data.get("photo_url") or "",
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (cur.lastrowid,),
                ).fetchone()
                return self._user_from_row(row)

    def get_user_by_telegram_id(self, telegram_id: int) -> UserOut | None:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE telegram_id = ?",
                    (telegram_id,),
                ).fetchone()
                return self._user_from_row(row) if row else None

    def get_user_by_id(self, user_id: int) -> UserOut | None:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (user_id,),
                ).fetchone()
                return self._user_from_row(row) if row else None

    def get_user_by_phone(self, phone: str) -> UserOut | None:
        try:
            normalized = normalize_phone(phone)
        except ValueError:
            return None
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE phone = ?",
                    (normalized,),
                ).fetchone()
                return self._user_from_row(row) if row else None

    def create_client_account(
        self,
        *,
        phone: str,
        password: str,
        first_name: str = "",
        last_name: str = "",
        manager_user_id: int | None = None,
        consent_marketing: bool = False,
        consent_service: bool = False,
    ) -> UserOut:
        normalized = normalize_phone(phone)
        pwd = (password or "").strip()
        if len(pwd) < 4:
            raise ValueError("Пароль слишком короткий (минимум 4 символа)")
        tg_id = synthetic_telegram_id(normalized)
        now = _now()
        owner_id = int(manager_user_id) if manager_user_id else None
        with self._lock:
            with self._conn() as conn:
                clash = conn.execute(
                    "SELECT id FROM users WHERE phone = ?",
                    (normalized,),
                ).fetchone()
                if clash:
                    raise ValueError("Клиент с таким телефоном уже есть")
                if owner_id:
                    mgr = conn.execute(
                        "SELECT id FROM users WHERE id = ?",
                        (owner_id,),
                    ).fetchone()
                    if not mgr:
                        owner_id = None
                # Rare synthetic id collision with a real Telegram account
                for _ in range(5):
                    taken = conn.execute(
                        "SELECT id FROM users WHERE telegram_id = ?",
                        (tg_id,),
                    ).fetchone()
                    if not taken:
                        break
                    tg_id = synthetic_telegram_id(f"{normalized}:{tg_id}")
                else:
                    raise ValueError("Не удалось выделить id аккаунта")
                try:
                    cur = conn.execute(
                        """
                        INSERT INTO users (
                          telegram_id, username, first_name, last_name, photo_url,
                          phone, password_hash, is_manager, manager_user_id,
                          consent_marketing, consent_service, created_at
                        )
                        VALUES (?, ?, ?, ?, '', ?, ?, 0, ?, ?, ?, ?)
                        """,
                        (
                            tg_id,
                            normalized,
                            (first_name or "").strip() or "Клиент",
                            (last_name or "").strip(),
                            normalized,
                            hash_password(pwd),
                            owner_id,
                            1 if consent_marketing else 0,
                            1 if consent_service else 0,
                            now,
                        ),
                    )
                    conn.commit()
                except sqlite3.IntegrityError as exc:
                    conn.rollback()
                    raise ValueError("Клиент с таким телефоном уже есть") from exc
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (cur.lastrowid,),
                ).fetchone()
                return self._user_from_row(row)

    def get_user(self, user_id: int) -> UserOut | None:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (int(user_id),),
                ).fetchone()
                return self._user_from_row(row) if row else None

    def manager_owns_client(self, *, manager_id: int, client_user_id: int) -> bool:
        """True if client was created/assigned to this manager."""
        client = self.get_user(client_user_id)
        if not client:
            return False
        return int(client.manager_user_id or 0) == int(manager_id)

    def assign_client_manager(
        self,
        user_id: int,
        *,
        manager_user_id: int,
        expected_manager_user_id: int,
    ) -> UserOut:
        """Transfer a client and all their deals together, rejecting stale lists."""
        with self._lock:
            with self._conn() as conn:
                # Serialize validation and writes across API workers as well.
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if not row:
                    raise KeyError(user_id)
                client = self._user_from_row(row)
                if client.is_admin or client.is_manager or client.is_logist:
                    raise ValueError("Назначить менеджера можно только клиенту")
                if client.manager_user_id != expected_manager_user_id:
                    raise ClientManagerConflictError(
                        "Менеджер клиента уже изменился. Список обновлён, повторите выбор."
                    )
                manager_id = self._require_manager_id(conn, manager_user_id)
                conn.execute(
                    "UPDATE users SET manager_user_id = ? WHERE id = ?",
                    (manager_id, user_id),
                )
                # created_by_user_id is the existing deal assignee field.
                conn.execute(
                    "UPDATE deals SET created_by_user_id = ?, updated_at = ? WHERE user_id = ?",
                    (manager_id, _now(), user_id),
                )
                updated = conn.execute(
                    "SELECT * FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                conn.commit()
                return self._user_from_row(updated)

    def rename_client(self, user_id: int, *, first_name: str, last_name: str, actor: UserOut) -> UserOut:
        first_name, last_name = first_name.strip(), last_name.strip()
        if not first_name or len(first_name) > 80 or len(last_name) > 80:
            raise ValueError("Укажите имя и фамилию длиной до 80 символов")
        with self._lock:
            with self._conn() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                if not row:
                    raise KeyError(user_id)
                client = self._user_from_row(row)
                if client.is_admin or client.is_manager or client.is_logist:
                    raise ValueError("Переименовать можно только клиента")
                if not actor.is_admin and (not actor.is_manager or actor.id <= 0 or client.manager_user_id != actor.id):
                    raise PermissionError("Можно переименовать только своего клиента")
                conn.execute("UPDATE users SET first_name = ?, last_name = ? WHERE id = ?", (first_name, last_name, user_id))
                updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
                conn.commit()
                return self._user_from_row(updated)

    def _require_deal_write(self, conn: sqlite3.Connection, deal_id: int, actor: UserOut) -> None:
        row = conn.execute(
            "SELECT d.created_by_user_id, u.manager_user_id FROM deals d "
            "LEFT JOIN users u ON u.id = d.user_id WHERE d.id = ?", (deal_id,),
        ).fetchone()
        if not row:
            raise KeyError(deal_id)
        if not actor.is_admin and (
            not actor.is_manager or actor.id <= 0 or
            actor.id not in (row["created_by_user_id"], row["manager_user_id"])
        ):
            raise PermissionError("Можно изменять только автомобили своих клиентов")

    @contextmanager
    def _remove_media_files(self, paths: list[str]):
        """Stage files beside their originals; restore them if the DB write fails."""
        staged: list[tuple[Path, Path]] = []
        uploads = self._uploads().resolve()
        try:
            for relative in paths:
                if not relative:
                    continue
                original = uploads / relative
                if not original.resolve().is_relative_to(uploads):
                    raise ValueError("Недопустимый путь фотографии")
                if original.is_file():
                    hidden = original.with_name(f".deleted-{uuid.uuid4().hex}-{original.name}")
                    original.replace(hidden)
                    staged.append((original, hidden))
            yield
        except BaseException:
            for original, hidden in reversed(staged):
                hidden.replace(original)
            raise
        else:
            for _, hidden in staged:
                try:
                    hidden.unlink(missing_ok=True)
                except OSError:
                    logging.getLogger(__name__).warning("Could not clean up deleted media %s", hidden, exc_info=True)

    def delete_deal_photo(self, deal_id: int, media_id: int, *, actor: UserOut) -> None:
        with self._lock:
            with self._conn() as conn:
                conn.execute("BEGIN IMMEDIATE")
                self._require_deal_write(conn, deal_id, actor)
                media = conn.execute(
                    "SELECT path FROM deal_media WHERE id = ? AND deal_id = ? AND kind = 'photo' AND claim_id IS NULL",
                    (media_id, deal_id),
                ).fetchone()
                if not media:
                    raise KeyError(media_id)
                with self._remove_media_files([str(media["path"] or "")]):
                    conn.execute("DELETE FROM deal_media WHERE id = ?", (media_id,))
                    conn.execute("UPDATE deals SET updated_at = ? WHERE id = ?", (_now(), deal_id))
                    conn.commit()

    def delete_deal(self, deal_id: int, *, actor: UserOut) -> None:
        with self._lock:
            with self._conn() as conn:
                conn.execute("BEGIN IMMEDIATE")
                self._require_deal_write(conn, deal_id, actor)
                paths = [str(row["path"] or "") for row in conn.execute("SELECT path FROM deal_media WHERE deal_id = ?", (deal_id,))]
                with self._remove_media_files(paths):
                    conn.execute("DELETE FROM deal_claims WHERE deal_id = ?", (deal_id,))
                    # FK cascades remove stages, gallery, dismantle map and this
                    # car's container assignment; the container itself stays.
                    conn.execute("DELETE FROM deals WHERE id = ?", (deal_id,))
                    conn.commit()

    def delete_user(self, user_id: int) -> None:
        """Удалить аккаунт без сделок вместе с избранным, поисками и просчётами.

        KeyError — нет такого; ValueError — есть сделки (их сначала удаляют или переносят).
        """
        with self._lock:
            with self._conn() as conn:
                if not conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
                    raise KeyError(user_id)
                deals = conn.execute(
                    "SELECT COUNT(*) FROM deals WHERE user_id = ?", (user_id,)
                ).fetchone()[0]
                if deals:
                    raise ValueError(f"У аккаунта есть сделки ({deals}) — удалить нельзя")
                tables = {
                    r[0]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                }
                if "car_searches" in tables:
                    if "car_search_hits" in tables:
                        conn.execute(
                            "DELETE FROM car_search_hits WHERE search_id IN "
                            "(SELECT id FROM car_searches WHERE user_id = ?)",
                            (user_id,),
                        )
                    conn.execute("DELETE FROM car_searches WHERE user_id = ?", (user_id,))
                for table in ("favorites", "quote_history", "deal_claims"):
                    if table in tables:
                        conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
                # Если удаляли менеджера — его клиенты остаются без закрепления.
                conn.execute(
                    "UPDATE users SET manager_user_id = NULL WHERE manager_user_id = ?", (user_id,)
                )
                conn.execute("DELETE FROM users WHERE id = ?", (user_id,))

    def set_client_password(self, user_id: int, password: str) -> UserOut:
        pwd = (password or "").strip()
        if len(pwd) < 4:
            raise ValueError("Пароль слишком короткий (минимум 4 символа)")
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (int(user_id),),
                ).fetchone()
                if not row:
                    raise KeyError("user not found")
                phone = ""
                if "phone" in row.keys():
                    phone = str(row["phone"] or "")
                if not phone:
                    raise ValueError("У этого пользователя нет входа по телефону")
                # Нельзя сбрасывать пароль менеджерам/админам через этот метод
                is_mgr = False
                if "is_manager" in row.keys():
                    is_mgr = bool(int(row["is_manager"] or 0))
                if "is_logist" in row.keys():
                    is_mgr = is_mgr or bool(int(row["is_logist"] or 0))
                tid = int(row["telegram_id"])
                if is_mgr or is_admin_telegram(tid):
                    raise ValueError("Нельзя сменить пароль сотруднику этим способом")
                conn.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?",
                    (hash_password(pwd), int(user_id)),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (int(user_id),),
                ).fetchone()
                return self._user_from_row(row)

    def set_user_credentials(
        self,
        user_id: int,
        *,
        phone: str | None = None,
        password: str | None = None,
    ) -> UserOut:
        """Админ: сменить логин (телефон) и/или пароль любому, включая сотрудников."""
        normalized = normalize_phone(phone) if phone is not None and phone.strip() else None
        pwd = (password or "").strip() if password is not None else None
        if pwd is not None and len(pwd) < 4:
            raise ValueError("Пароль слишком короткий (минимум 4 символа)")
        if normalized is None and pwd is None:
            raise ValueError("Укажите новый логин или пароль")
        with self._lock:
            with self._conn() as conn:
                row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
                if not row:
                    raise KeyError("user not found")
                old_phone = str(row["phone"] or "") if "phone" in row.keys() else ""
                if normalized is not None and normalized != old_phone:
                    clash = conn.execute(
                        "SELECT id FROM users WHERE phone = ? AND id != ?",
                        (normalized, int(user_id)),
                    ).fetchone()
                    if clash:
                        raise ValueError("Этот телефон уже занят другим аккаунтом")
                    conn.execute("UPDATE users SET phone = ? WHERE id = ?", (normalized, int(user_id)))
                    # У аккаунтов по телефону username = телефон — обновляем вместе.
                    if old_phone and str(row["username"] or "") == old_phone:
                        conn.execute(
                            "UPDATE users SET username = ? WHERE id = ?", (normalized, int(user_id))
                        )
                    old_phone = normalized
                if pwd is not None:
                    if not old_phone:
                        raise ValueError("Сначала задайте логин (телефон) — без него пароль не работает")
                    conn.execute(
                        "UPDATE users SET password_hash = ? WHERE id = ?",
                        (hash_password(pwd), int(user_id)),
                    )
                conn.commit()
                row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
                return self._user_from_row(row)

    def authenticate_phone(self, phone: str, password: str) -> UserOut | None:
        try:
            normalized = normalize_phone(phone)
        except ValueError:
            return None
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE phone = ?",
                    (normalized,),
                ).fetchone()
                if not row:
                    return None
                keys = row.keys()
                stored = str(row["password_hash"] or "") if "password_hash" in keys else ""
                if not stored or not verify_password(password, stored):
                    return None
                return self._user_from_row(row)

    def set_user_consents(
        self,
        user_id: int,
        *,
        consent_service: bool | None = None,
        consent_marketing: bool | None = None,
    ) -> UserOut | None:
        """Update marketing/service consent flags; None = leave unchanged."""
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (int(user_id),),
                ).fetchone()
                if not row:
                    return None
                keys = row.keys()
                if consent_service is not None and "consent_service" in keys:
                    conn.execute(
                        "UPDATE users SET consent_service = ? WHERE id = ?",
                        (1 if consent_service else 0, int(user_id)),
                    )
                if consent_marketing is not None and "consent_marketing" in keys:
                    conn.execute(
                        "UPDATE users SET consent_marketing = ? WHERE id = ?",
                        (1 if consent_marketing else 0, int(user_id)),
                    )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (int(user_id),),
                ).fetchone()
                return self._user_from_row(row) if row else None

    def _ensure_stages(self, conn: sqlite3.Connection, deal_id: int) -> None:
        for i, key in enumerate(STAGE_KEYS):
            status: StageStatus = "active" if i == 0 else "pending"
            conn.execute(
                """
                INSERT OR IGNORE INTO deal_stages (deal_id, stage_key, status, note, updated_at)
                VALUES (?, ?, ?, '', NULL)
                """,
                (deal_id, key, status),
            )

    def _media_url(self, media_id: int) -> str:
        prefix = get_settings().api_prefix.rstrip("/")
        return f"{prefix}/media/{media_id}"

    @staticmethod
    def _specs_from_row(row: sqlite3.Row, keys: Any) -> DealSpecs:
        if "specs_json" not in keys or not row["specs_json"]:
            return DealSpecs()
        try:
            raw = json.loads(str(row["specs_json"] or "{}"))
            if not isinstance(raw, dict):
                return DealSpecs()
            return DealSpecs(
                location=str(raw.get("location") or ""),
                odometer=str(raw.get("odometer") or ""),
                category=str(raw.get("category") or ""),
                body_style=str(raw.get("body_style") or ""),
                engine=str(raw.get("engine") or ""),
                cylinders=str(raw.get("cylinders") or ""),
                fuel=str(raw.get("fuel") or ""),
                transmission=str(raw.get("transmission") or ""),
                drive=str(raw.get("drive") or ""),
                exterior_color=str(raw.get("exterior_color") or ""),
                primary_damage=str(raw.get("primary_damage") or ""),
                secondary_damage=str(raw.get("secondary_damage") or ""),
                loss_type=str(raw.get("loss_type") or ""),
                start_code=str(raw.get("start_code") or ""),
                key_info=str(raw.get("key_info") or ""),
                sale_document=str(raw.get("sale_document") or ""),
                seller=str(raw.get("seller") or ""),
            )
        except (json.JSONDecodeError, TypeError, ValueError):
            return DealSpecs()

    @staticmethod
    def _specs_to_json(specs: DealSpecs | None) -> str:
        if specs is None:
            return "{}"
        return json.dumps(specs.model_dump(), ensure_ascii=False)

    def _normalize_kit_stages(self, conn: sqlite3.Connection, deal_id: int) -> None:
        """Kits only move auction → dismantle → road to Belarus."""
        rows = conn.execute(
            "SELECT stage_key, status FROM deal_stages WHERE deal_id = ?",
            (deal_id,),
        ).fetchall()
        by_key = {r["stage_key"]: r["status"] for r in rows}
        now = _now()
        hidden = [key for key in STAGE_KEYS if key not in KIT_STAGE_KEYS]
        if hidden:
            conn.execute(
                f"""
                UPDATE deal_stages
                SET status = 'pending', updated_at = ?
                WHERE deal_id = ? AND status = 'active'
                  AND stage_key IN ({",".join("?" for _ in hidden)})
                """,
                (now, deal_id, *hidden),
            )
        visible_active = any(by_key.get(key) == "active" for key in KIT_STAGE_KEYS)
        all_done = all(by_key.get(key) == "done" for key in KIT_STAGE_KEYS)
        if not visible_active and not all_done:
            for key in KIT_STAGE_KEYS:
                if by_key.get(key) != "done":
                    conn.execute(
                        """
                        UPDATE deal_stages
                        SET status = 'active', updated_at = ?
                        WHERE deal_id = ? AND stage_key = ?
                        """,
                        (now, deal_id, key),
                    )
                    break
        if all_done:
            conn.execute(
                """
                UPDATE deals
                SET status = 'completed', updated_at = ?
                WHERE id = ? AND status = 'active'
                """,
                (now, deal_id),
            )

    def _load_stages(
        self,
        conn: sqlite3.Connection,
        deal_id: int,
        *,
        origin_point: OriginPoint = "dismantle",
        kind: DealKind = "kit",
    ) -> list[DealStageOut]:
        self._ensure_stages(conn, deal_id)
        if kind == "kit":
            self._normalize_kit_stages(conn, deal_id)
        rows = conn.execute(
            "SELECT * FROM deal_stages WHERE deal_id = ? ORDER BY id",
            (deal_id,),
        ).fetchall()
        by_key = {r["stage_key"]: r for r in rows}
        out: list[DealStageOut] = []
        for key in stage_keys_for_kind(kind):
            label = stage_label(key, kind=kind, origin_point=origin_point)
            r = by_key.get(key)
            if not r:
                out.append(
                    DealStageOut(
                        key=key,
                        label=label,
                        status="pending",
                        note="",
                        updated_at=None,
                    )
                )
                continue
            out.append(
                DealStageOut(
                    key=key,  # type: ignore[arg-type]
                    label=label,
                    status=r["status"],  # type: ignore[arg-type]
                    note=r["note"] or "",
                    updated_at=r["updated_at"],
                )
            )
        return out

    def _deal_origin(self, row: sqlite3.Row) -> tuple[OriginRegion, OriginPoint]:
        region = row["origin_region"] if "origin_region" in row.keys() else "usa"
        point = row["origin_point"] if "origin_point" in row.keys() else "dismantle"
        if region not in ("usa", "uk", "china", "korea"):
            region = "usa"
        if point not in ("dismantle", "port"):
            point = "dismantle"
        return region, point  # type: ignore[return-value]

    def _deal_kind(self, row: sqlite3.Row) -> DealKind:
        keys = row.keys()
        if "kind" in keys and row["kind"] in ("car", "kit"):
            return row["kind"]  # type: ignore[return-value]
        # Legacy fallback from origin_point
        _, point = self._deal_origin(row)
        return "car" if point == "port" else "kit"

    def _deal_from_row(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        *,
        with_details: bool = True,
    ) -> DealOut:
        deal_id = int(row["id"])
        region, point = self._deal_origin(row)
        kind = self._deal_kind(row)
        # Keep point in sync with kind for stage labels / map gating
        point = origin_point_for_kind(kind)
        keys = row.keys()
        price = float(row["price"]) if "price" in keys and row["price"] is not None else 0.0
        currency = row["currency"] if "currency" in keys and row["currency"] else "USD"
        if currency not in ("USD", "GBP"):
            currency = "USD"

        client_tg = 0
        client_name = ""
        client_username = ""
        user_row = conn.execute(
            "SELECT telegram_id, username, first_name, last_name, manager_user_id FROM users WHERE id = ?",
            (int(row["user_id"]),),
        ).fetchone()
        if user_row:
            client_tg = int(user_row["telegram_id"] or 0)
            client_username = user_row["username"] or ""
            parts = [user_row["first_name"] or "", user_row["last_name"] or ""]
            client_name = " ".join(p for p in parts if p).strip()

        manager_tg = 0
        manager_user_id = 0
        manager_name = ""
        manager_username = ""
        if "created_by_user_id" in keys and row["created_by_user_id"]:
            manager_user_id = int(row["created_by_user_id"])
            mgr = conn.execute(
                "SELECT telegram_id, username, first_name, last_name FROM users WHERE id = ?",
                (manager_user_id,),
            ).fetchone()
            if mgr:
                manager_tg = int(mgr["telegram_id"] or 0)
                manager_username = mgr["username"] or ""
                manager_name = " ".join(
                    p for p in (mgr["first_name"] or "", mgr["last_name"] or "") if p
                ).strip()

        def _due(col: str) -> str | None:
            if col not in keys or not row[col]:
                return None
            return str(row[col])

        p1 = bool(int(row["payment_stage1_paid"] or 0)) if "payment_stage1_paid" in keys else False
        p2 = bool(int(row["payment_stage2_paid"] or 0)) if "payment_stage2_paid" in keys else False
        p1_at = (
            str(row["payment_stage1_at"])
            if "payment_stage1_at" in keys and row["payment_stage1_at"]
            else None
        )
        p2_at = (
            str(row["payment_stage2_at"])
            if "payment_stage2_at" in keys and row["payment_stage2_at"]
            else None
        )

        lot_url = ""
        if "lot_url" in keys and row["lot_url"]:
            lot_url = str(row["lot_url"])
        tracking_url = ""
        if "tracking_url" in keys and row["tracking_url"]:
            tracking_url = str(row["tracking_url"]).strip()
        dismantle_photos_url = ""
        if "dismantle_photos_url" in keys and row["dismantle_photos_url"]:
            dismantle_photos_url = str(row["dismantle_photos_url"]).strip()
        specs = self._specs_from_row(row, keys)

        return DealOut(
            id=deal_id,
            title=row["title"],
            vin=row["vin"] or "",
            lot_number=row["lot_number"] or "",
            lot_url=lot_url,
            tracking_url=tracking_url,
            car_status=(row["car_status"] if "car_status" in keys else "") or "",
            dismantle_photos_url=dismantle_photos_url,
            status=row["status"],  # type: ignore[arg-type]
            note=row["note"] or "",
            price=price,
            currency=currency,  # type: ignore[arg-type]
            kind=kind,
            origin_region=region,
            origin_point=point,
            dismantle_yard=row["dismantle_yard"] if "dismantle_yard" in row.keys() else "",
            specs=specs,
            client_telegram_id=client_tg,
            client_name=client_name,
            client_username=client_username,
            client_manager_user_id=int(user_row["manager_user_id"] or 0) if user_row else 0,
            purchase_date=row["purchase_date"] or None,
            manager_user_id=manager_user_id,
            manager_telegram_id=manager_tg,
            manager_name=manager_name,
            manager_username=manager_username,
            payment_stage1_paid=p1,
            payment_stage1_at=p1_at,
            payment_stage1_due=_due("payment_stage1_due"),
            payment_stage2_paid=p2,
            payment_stage2_at=p2_at,
            payment_stage2_due=_due("payment_stage2_due"),
            created_at=row["created_at"] or "",
            updated_at=row["updated_at"] or "",
            stages=(
                self._load_stages(conn, deal_id, origin_point=point, kind=kind)
                if with_details
                else []
            ),
            media=self._load_media(conn, deal_id) if with_details else [],
            claims=self._load_claims(conn, deal_id) if with_details else [],
        )

    def _load_claims(self, conn: sqlite3.Connection, deal_id: int) -> list[DealClaimOut]:
        rows = conn.execute(
            "SELECT * FROM deal_claims WHERE deal_id = ? ORDER BY id DESC",
            (deal_id,),
        ).fetchall()
        return [
            DealClaimOut(
                id=int(r["id"]),
                deal_id=deal_id,
                text=r["text"] or "",
                status=r["status"],  # type: ignore[arg-type]
                created_at=r["created_at"] or "",
                photos=self._load_media(conn, deal_id, claim_id=int(r["id"])),
            )
            for r in rows
        ]

    def _load_media(
        self,
        conn: sqlite3.Connection,
        deal_id: int,
        *,
        claim_id: int | None = None,
    ) -> list[DealMediaOut]:
        # Фото из заметок клиента живут в своей заметке, а не в галерее сделки.
        if claim_id is None:
            rows = conn.execute(
                "SELECT * FROM deal_media WHERE deal_id = ? AND claim_id IS NULL ORDER BY id",
                (deal_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM deal_media WHERE deal_id = ? AND claim_id = ? ORDER BY id",
                (deal_id, claim_id),
            ).fetchall()
        uploads = self._uploads()
        out: list[DealMediaOut] = []
        for r in rows:
            # Не отдаём ссылки на файлы, которых нет на диске (иначе 404 в UI)
            rel = str(r["path"] or "").strip()
            if rel and not (uploads / rel).is_file():
                continue
            out.append(
                DealMediaOut(
                    id=int(r["id"]),
                    deal_id=deal_id,
                    stage_key=r["stage_key"],  # type: ignore[arg-type]
                    kind=r["kind"],  # type: ignore[arg-type]
                    url=self._media_url(int(r["id"])),
                    filename=r["filename"] or "",
                    caption=r["caption"] or "",
                    created_at=r["created_at"] or "",
                )
            )
        return out

    def list_deals_for_user(self, user_id: int) -> list[DealOut]:
        with self._lock:
            with self._conn() as conn:
                rows = conn.execute(
                    # A deal is created when a purchased car is added. Keep the
                    # client's list in purchase order; progress edits must not
                    # move a car around. ID is a stable tie-breaker.
                    "SELECT * FROM deals WHERE user_id = ? ORDER BY created_at ASC, id ASC",
                    (user_id,),
                ).fetchall()
                return [self._deal_from_row(conn, r, with_details=True) for r in rows]

    def list_all_deals(self) -> list[DealOut]:
        with self._lock:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM deals ORDER BY updated_at DESC"
                ).fetchall()
                return [self._deal_from_row(conn, r, with_details=True) for r in rows]

    def list_deals_for_manager(self, manager_id: int) -> list[DealOut]:
        """Deals assigned to the manager or belonging to the manager's clients."""
        with self._lock:
            with self._conn() as conn:
                rows = conn.execute(
                    """
                    SELECT d.* FROM deals d
                    LEFT JOIN users u ON u.id = d.user_id
                    WHERE d.created_by_user_id = ? OR u.manager_user_id = ?
                    ORDER BY d.updated_at DESC
                    """,
                    (manager_id, manager_id),
                ).fetchall()
                return [self._deal_from_row(conn, r, with_details=True) for r in rows]

    def manager_owns_deal(self, *, manager_id: int, deal_id: int) -> bool:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    """
                    SELECT 1 FROM deals d
                    LEFT JOIN users u ON u.id = d.user_id
                    WHERE d.id = ? AND (d.created_by_user_id = ? OR u.manager_user_id = ?)
                    """,
                    (deal_id, manager_id, manager_id),
                ).fetchone()
                return row is not None

    def media_deal_id(self, media_id: int) -> int | None:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT deal_id FROM deal_media WHERE id = ?", (media_id,)
                ).fetchone()
                return int(row["deal_id"]) if row else None

    def list_users(self) -> list[UserOut]:
        with self._lock:
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT * FROM users ORDER BY created_at DESC"
                ).fetchall()
                return [self._user_from_row(r) for r in rows]

    def set_user_manager(self, user_id: int, is_manager: bool) -> UserOut | None:
        return self.set_user_roles(user_id, is_manager=is_manager)

    def set_user_roles(
        self,
        user_id: int,
        *,
        is_manager: bool | None = None,
        is_logist: bool | None = None,
    ) -> UserOut | None:
        """Set staff roles; None leaves that role as it is."""
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (int(user_id),),
                ).fetchone()
                if not row:
                    return None
                if is_manager is not None:
                    conn.execute(
                        "UPDATE users SET is_manager = ? WHERE id = ?",
                        (1 if is_manager else 0, int(user_id)),
                    )
                if is_logist is not None:
                    conn.execute(
                        "UPDATE users SET is_logist = ? WHERE id = ?",
                        (1 if is_logist else 0, int(user_id)),
                    )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?",
                    (int(user_id),),
                ).fetchone()
                return self._user_from_row(row)

    def _require_manager_id(self, conn: sqlite3.Connection, user_id: int) -> int:
        row = conn.execute(
            "SELECT id, telegram_id, is_manager FROM users WHERE id = ?",
            (int(user_id),),
        ).fetchone()
        if not row:
            raise ValueError("Менеджер не найден")
        flagged = bool(int(row["is_manager"] or 0)) if "is_manager" in row.keys() else False
        if not flagged and not is_admin_telegram(int(row["telegram_id"])):
            raise ValueError("Сначала назначьте этого человека менеджером")
        return int(row["id"])

    def get_deal(self, deal_id: int) -> DealOut | None:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM deals WHERE id = ?",
                    (deal_id,),
                ).fetchone()
                if not row:
                    return None
                return self._deal_from_row(conn, row, with_details=True)

    def get_deal_owner_id(self, deal_id: int) -> int | None:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT user_id FROM deals WHERE id = ?",
                    (deal_id,),
                ).fetchone()
                return int(row["user_id"]) if row else None

    def create_deal(
        self,
        data: DealCreate,
        *,
        created_by_user_id: int | None = None,
        required_manager_user_id: int | None = None,
    ) -> DealOut:
        with self._lock:
            with self._conn() as conn:
                # A transfer must run either before this check or after insertion.
                conn.execute("BEGIN IMMEDIATE")
                user = conn.execute(
                    "SELECT id, manager_user_id FROM users WHERE telegram_id = ?",
                    (data.telegram_id,),
                ).fetchone()
                if not user:
                    raise KeyError("user not found")
                if (
                    required_manager_user_id is not None
                    and int(user["manager_user_id"] or 0) != required_manager_user_id
                ):
                    raise PermissionError("Добавлять сделки можно только своим клиентам")

                user_id = int(user["id"])
                kind: DealKind = data.kind if data.kind in ("car", "kit") else "kit"
                origin_point = origin_point_for_kind(kind)
                # Машинокомплект: только США / Англия (карта разбора)
                region: OriginRegion = data.origin_region
                if kind == "kit" and region not in ("usa", "uk"):
                    region = "usa"
                yard = data.dismantle_yard if kind == "kit" and region == "usa" else ""
                # Приоритет: явно переданный → закреплённый за клиентом → кто создаёт сделку
                client_owner = 0
                try:
                    client_owner = int(user["manager_user_id"] or 0)
                except (KeyError, TypeError, ValueError):
                    client_owner = 0
                if data.manager_user_id:
                    manager_id = self._require_manager_id(conn, int(data.manager_user_id))
                elif client_owner > 0:
                    try:
                        manager_id = self._require_manager_id(conn, client_owner)
                    except ValueError:
                        manager_id = (
                            int(created_by_user_id) if created_by_user_id else None
                        )
                else:
                    manager_id = int(created_by_user_id) if created_by_user_id else None
                due1 = _due_date(data.payment_stage1_due)
                due2 = _due_date(data.payment_stage2_due)
                tracking = (data.tracking_url or "").strip() if kind == "car" else ""
                dismantle_photos = (
                    (data.dismantle_photos_url or "").strip() if kind == "kit" else ""
                )
                specs_json = self._specs_to_json(data.specs)

                now = _now()
                cur = conn.execute(
                    """
                    INSERT INTO deals (
                      user_id, title, vin, lot_number, lot_url, tracking_url,
                      dismantle_photos_url, status, note,
                      price, currency, kind, origin_region, origin_point, dismantle_yard,
                      specs_json, created_by_user_id, payment_stage1_due, payment_stage2_due,
                      created_at, updated_at, purchase_date, dismantle_template_defaults
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        user_id,
                        data.title.strip(),
                        data.vin.strip(),
                        data.lot_number.strip(),
                        (data.lot_url or "").strip(),
                        tracking,
                        dismantle_photos,
                        data.status,
                        data.note.strip(),
                        float(data.price or 0),
                        data.currency if data.currency in ("USD", "GBP") else "USD",
                        kind,
                        region,
                        origin_point,
                        yard,
                        specs_json,
                        manager_id,
                        due1,
                        due2,
                        now,
                        now,
                        data.purchase_date.isoformat() if data.purchase_date else None,
                    ),
                )
                deal_id = int(cur.lastrowid)
                self._ensure_stages(conn, deal_id)
                conn.commit()
                row = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
                return self._deal_from_row(conn, row)

    def get_deal_manager_telegram_id(self, deal_id: int) -> int:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT created_by_user_id FROM deals WHERE id = ?",
                    (deal_id,),
                ).fetchone()
                if not row or not row["created_by_user_id"]:
                    return 0
                mgr = conn.execute(
                    "SELECT telegram_id FROM users WHERE id = ?",
                    (int(row["created_by_user_id"]),),
                ).fetchone()
                return int(mgr["telegram_id"] or 0) if mgr else 0

    def was_dismantle_completed(self, deal_id: int) -> bool:
        with self._lock:
            with self._conn() as conn:
                meta = conn.execute(
                    "SELECT completed FROM deal_dismantle_meta WHERE deal_id = ?",
                    (deal_id,),
                ).fetchone()
                if meta is None or "completed" not in meta.keys():
                    return False
                return bool(int(meta["completed"] or 0))

    def update_deal(self, deal_id: int, data: DealUpdate) -> DealOut | None:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
                if not row:
                    return None
                fields: dict[str, Any] = {}
                if "purchase_date" in data.model_fields_set:
                    fields["purchase_date"] = data.purchase_date.isoformat() if data.purchase_date else None
                if data.title is not None:
                    fields["title"] = data.title.strip()
                if data.vin is not None:
                    fields["vin"] = data.vin.strip()
                if data.lot_number is not None:
                    fields["lot_number"] = data.lot_number.strip()
                if data.lot_url is not None:
                    fields["lot_url"] = data.lot_url.strip()
                if data.tracking_url is not None:
                    fields["tracking_url"] = data.tracking_url.strip()
                if data.dismantle_photos_url is not None:
                    fields["dismantle_photos_url"] = data.dismantle_photos_url.strip()
                if data.specs is not None:
                    fields["specs_json"] = self._specs_to_json(data.specs)
                if data.note is not None:
                    fields["note"] = data.note.strip()
                if data.price is not None:
                    fields["price"] = float(data.price)
                if data.currency is not None:
                    fields["currency"] = data.currency if data.currency in ("USD", "GBP") else "USD"
                if data.status is not None:
                    fields["status"] = data.status
                if data.car_status is not None:
                    fields["car_status"] = data.car_status
                if data.origin_region is not None:
                    fields["origin_region"] = data.origin_region
                if data.dismantle_yard is not None and data.dismantle_yard != row["dismantle_yard"]:
                    # Другая разборка — другой бланк: отмеченная клиентом карта не должна исчезнуть.
                    if self.was_dismantle_completed(deal_id):
                        raise ValueError(
                            "Карта разбора уже заполнена. Снимите отметку, потом меняйте разборку"
                        )
                    fields["dismantle_yard"] = data.dismantle_yard
                if data.kind is not None:
                    kind: DealKind = data.kind if data.kind in ("car", "kit") else "kit"
                    fields["kind"] = kind
                    fields["origin_point"] = origin_point_for_kind(kind)
                    if kind == "kit":
                        cur_region = fields.get("origin_region") or row["origin_region"]
                        if cur_region not in ("usa", "uk"):
                            fields["origin_region"] = "usa"
                    if kind != "car":
                        fields["tracking_url"] = ""
                    if kind != "kit":
                        fields["dismantle_photos_url"] = ""
                elif data.origin_point is not None:
                    fields["origin_point"] = data.origin_point
                    fields["kind"] = "car" if data.origin_point == "port" else "kit"
                if data.manager_user_id is not None:
                    if int(data.manager_user_id) <= 0:
                        fields["created_by_user_id"] = None
                    else:
                        fields["created_by_user_id"] = self._require_manager_id(
                            conn, int(data.manager_user_id)
                        )
                if data.payment_stage1_due is not None:
                    fields["payment_stage1_due"] = _due_date(data.payment_stage1_due)
                if data.payment_stage2_due is not None:
                    fields["payment_stage2_due"] = _due_date(data.payment_stage2_due)
                if fields:
                    fields["updated_at"] = _now()
                    sets = ", ".join(f"{k}=?" for k in fields)
                    conn.execute(
                        f"UPDATE deals SET {sets} WHERE id = ?",
                        (*fields.values(), deal_id),
                    )
                    conn.commit()
                row = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
                return self._deal_from_row(conn, row)

    def update_payment_stage(
        self,
        deal_id: int,
        *,
        stage: int,
        paid: bool,
        paid_on: date | None = None,
    ) -> DealOut | None:
        if stage not in (1, 2):
            raise ValueError("stage must be 1 or 2")
        if paid_on is not None and paid_on > datetime.now(timezone.utc).date() + timedelta(days=1):
            raise ValueError("Дата оплаты не может быть в будущем")
        with self._lock:
            with self._conn() as conn:
                row = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
                if not row:
                    return None
                now = _now()
                # Выбранный день хранится датой без времени.
                paid_at = paid_on.isoformat() if paid_on else now
                paid_col = f"payment_stage{stage}_paid"
                at_col = f"payment_stage{stage}_at"
                # Stage 2 can only be closed if stage 1 is already paid (or closing both via reopen)
                if stage == 2 and paid:
                    p1 = 0
                    if "payment_stage1_paid" in row.keys():
                        p1 = int(row["payment_stage1_paid"] or 0)
                    if not p1:
                        raise ValueError("Сначала закройте этап 1 оплаты")
                # Reopening stage 1 also reopens stage 2
                if stage == 1 and not paid:
                    conn.execute(
                        """
                        UPDATE deals SET
                          payment_stage1_paid = 0,
                          payment_stage1_at = NULL,
                          payment_stage2_paid = 0,
                          payment_stage2_at = NULL,
                          updated_at = ?
                        WHERE id = ?
                        """,
                        (now, deal_id),
                    )
                else:
                    conn.execute(
                        f"""
                        UPDATE deals SET
                          {paid_col} = ?,
                          {at_col} = ?,
                          updated_at = ?
                        WHERE id = ?
                        """,
                        (1 if paid else 0, paid_at if paid else None, now, deal_id),
                    )
                conn.commit()
                row = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
                return self._deal_from_row(conn, row)

    def update_stage(
        self,
        deal_id: int,
        stage_key: StageKey,
        data: StageUpdate,
    ) -> DealOut | None:
        # Accept legacy keys from old clients
        # (existing method continues below)
        key: StageKey = LEGACY_STAGE_MAP.get(stage_key, stage_key)  # type: ignore[arg-type]
        if key not in STAGE_KEYS:
            return None
        with self._lock:
            with self._conn() as conn:
                row = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
                if not row:
                    return None
                self._ensure_stages(conn, deal_id)
                now = _now()
                # When marking a stage active, demote other actives to pending
                # (done stays done) so the map has a single "current" pin.
                if data.status == "active":
                    conn.execute(
                        """
                        UPDATE deal_stages
                        SET status = 'pending'
                        WHERE deal_id = ? AND status = 'active' AND stage_key != ?
                        """,
                        (deal_id, key),
                    )
                conn.execute(
                    """
                    UPDATE deal_stages
                    SET status = ?, note = ?, updated_at = ?
                    WHERE deal_id = ? AND stage_key = ?
                    """,
                    (data.status, data.note.strip(), now, deal_id, key),
                )
                # After "done", auto-activate the next stage so the route keeps moving.
                order = stage_keys_for_kind(self._deal_kind(row))
                if data.status == "done":
                    try:
                        idx = order.index(key)
                    except ValueError:
                        idx = -1
                    if 0 <= idx < len(order) - 1:
                        nxt = order[idx + 1]
                        conn.execute(
                            """
                            UPDATE deal_stages
                            SET status = 'pending'
                            WHERE deal_id = ? AND status = 'active' AND stage_key != ?
                            """,
                            (deal_id, nxt),
                        )
                        conn.execute(
                            """
                            UPDATE deal_stages
                            SET status = 'active', updated_at = ?
                            WHERE deal_id = ? AND stage_key = ? AND status != 'done'
                            """,
                            (now, deal_id, nxt),
                        )
                    elif idx == len(order) - 1:
                        conn.execute(
                            "UPDATE deals SET status = 'completed', updated_at = ? WHERE id = ?",
                            (now, deal_id),
                        )
                conn.execute(
                    "UPDATE deals SET updated_at = ? WHERE id = ?",
                    (now, deal_id),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
                return self._deal_from_row(conn, row)

    def add_media(
        self,
        *,
        deal_id: int,
        kind: MediaKind,
        content: bytes,
        filename: str,
        stage_key: StageKey | None = None,
        caption: str = "",
        content_type: str = "",
        claim_id: int | None = None,
    ) -> DealMediaOut:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute("SELECT id FROM deals WHERE id = ?", (deal_id,)).fetchone()
                if not row:
                    raise KeyError("deal not found")

                uploads = self._uploads()
                uploads.mkdir(parents=True, exist_ok=True)
                safe_name = Path(filename or "file").name
                ext = Path(safe_name).suffix[:16]
                stored = f"{deal_id}_{uuid.uuid4().hex}{ext}"
                dest = uploads / stored
                dest.write_bytes(content)

                now = _now()
                cur = conn.execute(
                    """
                    INSERT INTO deal_media (
                      deal_id, stage_key, kind, path, filename, caption, created_at, claim_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        deal_id,
                        stage_key,
                        kind,
                        stored,
                        safe_name,
                        caption.strip(),
                        now,
                        claim_id,
                    ),
                )
                conn.execute(
                    "UPDATE deals SET updated_at = ? WHERE id = ?",
                    (now, deal_id),
                )
                conn.commit()
                media_id = int(cur.lastrowid)
                return DealMediaOut(
                    id=media_id,
                    deal_id=deal_id,
                    stage_key=stage_key,
                    kind=kind,
                    url=self._media_url(media_id),
                    filename=safe_name,
                    caption=caption.strip(),
                    created_at=now,
                )

    def get_media_file(self, media_id: int) -> tuple[Path, str, str] | None:
        """Return (path, filename, kind) or None."""
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM deal_media WHERE id = ?",
                    (media_id,),
                ).fetchone()
                if not row:
                    return None
                path = self._uploads() / row["path"]
                if not path.is_file():
                    return None
                return path, row["filename"] or path.name, row["kind"] or "document"

    def create_claim(
        self,
        *,
        deal_id: int,
        user_id: int,
        text: str,
        photos: list[tuple[bytes, str, str]],
    ) -> DealOut:
        """Заметка клиента о недостаче. photos: (content, filename, content_type)."""
        with self._lock:
            with self._conn() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO deal_claims (deal_id, user_id, text, status, created_at)
                    VALUES (?, ?, ?, 'open', ?)
                    """,
                    (deal_id, user_id, text.strip(), _now()),
                )
                conn.commit()
                claim_id = int(cur.lastrowid)
            for content, filename, content_type in photos:
                self.add_media(
                    deal_id=deal_id,
                    kind="photo",
                    content=content,
                    filename=filename,
                    content_type=content_type,
                    claim_id=claim_id,
                )
            deal = self.get_deal(deal_id)
            if deal is None:
                raise KeyError("deal not found")
            return deal

    def set_claim_status(self, deal_id: int, claim_id: int, status: ClaimStatus) -> DealOut | None:
        with self._lock:
            with self._conn() as conn:
                cur = conn.execute(
                    "UPDATE deal_claims SET status = ? WHERE id = ? AND deal_id = ?",
                    (status, claim_id, deal_id),
                )
                conn.commit()
                if cur.rowcount == 0:
                    return None
            return self.get_deal(deal_id)

    def media_belongs_to_user(self, media_id: int, user_id: int) -> bool:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    """
                    SELECT d.user_id AS user_id
                    FROM deal_media m
                    JOIN deals d ON d.id = m.deal_id
                    WHERE m.id = ?
                    """,
                    (media_id,),
                ).fetchone()
                return bool(row) and int(row["user_id"]) == user_id

    def list_favorite_ids(self, user_id: int) -> list[tuple[str, str]]:
        """Return [(lot_id, created_at), ...] newest first."""
        with self._lock:
            with self._conn() as conn:
                rows = conn.execute(
                    """
                    SELECT lot_id, created_at FROM favorites
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    """,
                    (user_id,),
                ).fetchall()
                return [(str(r["lot_id"]), r["created_at"] or "") for r in rows]

    def is_favorite(self, user_id: int, lot_id: str) -> bool:
        with self._lock:
            with self._conn() as conn:
                row = conn.execute(
                    "SELECT 1 FROM favorites WHERE user_id = ? AND lot_id = ?",
                    (user_id, lot_id),
                ).fetchone()
                return bool(row)

    def add_favorite(self, user_id: int, lot_id: str) -> bool:
        """Returns True if newly added, False if already existed."""
        with self._lock:
            with self._conn() as conn:
                existing = conn.execute(
                    "SELECT 1 FROM favorites WHERE user_id = ? AND lot_id = ?",
                    (user_id, lot_id),
                ).fetchone()
                if existing:
                    return False
                conn.execute(
                    "INSERT INTO favorites (user_id, lot_id, created_at) VALUES (?, ?, ?)",
                    (user_id, lot_id, _now()),
                )
                conn.commit()
                return True

    def remove_favorite(self, user_id: int, lot_id: str) -> bool:
        with self._lock:
            with self._conn() as conn:
                cur = conn.execute(
                    "DELETE FROM favorites WHERE user_id = ? AND lot_id = ?",
                    (user_id, lot_id),
                )
                conn.commit()
                return cur.rowcount > 0

    def _dismantle_copy_target(self, conn: sqlite3.Connection, deal_id: int, actor: UserOut) -> sqlite3.Row:
        deal = conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
        if deal is None:
            raise KeyError("Автомобиль не найден")
        if deal["user_id"] != actor.id:
            self._require_deal_write(conn, deal_id, actor)
        if deal["origin_point"] != "dismantle":
            raise ValueError("Карта разбора доступна только для машинокомплектов")
        return deal

    @staticmethod
    def _dismantle_copy_content(conn: sqlite3.Connection, deal: sqlite3.Row) -> tuple[sqlite3.Row | None, list[sqlite3.Row]]:
        template = load_dismantle_template_for_deal(deal["origin_region"], deal["dismantle_yard"])
        keys = {str(item.get("key")) for item in template.get("items", [])}
        meta = conn.execute("SELECT * FROM deal_dismantle_meta WHERE deal_id = ?", (deal["id"],)).fetchone()
        cells = conn.execute("SELECT item_key, qty, packing, note FROM deal_dismantle_cells WHERE deal_id = ?", (deal["id"],)).fetchall()
        # A saved blank can explicitly clear a UK form's default quantity.
        # Preserve these rows independently of whether they look filled.
        return meta, [cell for cell in cells if cell["item_key"] in keys]

    @staticmethod
    def _dismantle_copy_rows(deal: sqlite3.Row, saved: list[sqlite3.Row]) -> list[tuple[str, str, str, str]]:
        template = load_dismantle_template_for_deal(deal["origin_region"], deal["dismantle_yard"])
        by_key = {cell["item_key"]: cell for cell in saved}
        result = []
        for item in template.get("items", []):
            key = str(item.get("key") or "")
            if not key:
                continue
            row = by_key.get(key)
            defaults = _dismantle_default_fields(item, bool(deal["dismantle_template_defaults"]))
            values = [str(row[field]) if row is not None else default
                      for field, default in zip(("qty", "packing", "note"), defaults)]
            result.append((key, *values))
        return result

    def list_dismantle_map_sources(self, deal_id: int, *, actor: UserOut) -> list[DismantleMapSourceOut]:
        with self._lock:
            with self._conn() as conn:
                conn.execute("BEGIN")
                target = self._dismantle_copy_target(conn, deal_id, actor)
                variant = map_variant_for_deal(target["origin_region"], target["dismantle_yard"])
                candidates = conn.execute(
                    "SELECT d.* FROM deals d LEFT JOIN deal_dismantle_meta m ON m.deal_id = d.id "
                    "WHERE d.user_id = ? AND d.id <> ? AND d.origin_point = 'dismantle' "
                    "ORDER BY COALESCE(m.updated_at, d.created_at) DESC, d.id DESC",
                    (target["user_id"], deal_id),
                ).fetchall()
                result = []
                for source in candidates:
                    if map_variant_for_deal(source["origin_region"], source["dismantle_yard"]) != variant:
                        continue
                    meta, cells = self._dismantle_copy_content(conn, source)
                    if not cells and not (meta and (meta["completed"] or str(meta["general_note"] or "").strip())):
                        continue
                    saved_keys = {cell["item_key"] for cell in cells}
                    filled_count = sum(key in saved_keys or any(value.strip() for value in values)
                                       for key, *values in self._dismantle_copy_rows(source, cells))
                    result.append(DismantleMapSourceOut(
                        deal_id=source["id"], deal_title=source["title"], vin=source["vin"], lot_number=source["lot_number"],
                        filled_cells=filled_count, completed=bool(meta and meta["completed"]), updated_at=meta["updated_at"] if meta else None,
                    ))
                return result

    def copy_dismantle_map(self, deal_id: int, source_deal_id: int, *, actor: UserOut) -> DismantleMapOut:
        with self._lock:
            with self._conn() as conn:
                conn.execute("BEGIN IMMEDIATE")
                target = self._dismantle_copy_target(conn, deal_id, actor)
                if deal_id == source_deal_id:
                    raise ValueError("Выберите карту другой машины")
                source = conn.execute("SELECT * FROM deals WHERE id = ?", (source_deal_id,)).fetchone()
                if source is None:
                    raise KeyError("Машина-образец не найдена")
                if source["user_id"] != target["user_id"]:
                    raise PermissionError("Образец можно выбрать только из машин этого клиента")
                if source["origin_point"] != "dismantle" or map_variant_for_deal(source["origin_region"], source["dismantle_yard"]) != map_variant_for_deal(target["origin_region"], target["dismantle_yard"]):
                    raise ValueError("У машин должны совпадать бланки карты разбора")
                target_meta, target_cells = self._dismantle_copy_content(conn, target)
                if target_cells or (target_meta and (target_meta["completed"] or str(target_meta["general_note"] or "").strip())):
                    raise DismantleCopyConflictError("Выбор образца доступен только для пустой, незавершённой карты")
                source_meta, source_cells = self._dismantle_copy_content(conn, source)
                general_note = str(source_meta["general_note"] or "") if source_meta else ""
                if not source_cells and not general_note.strip() and not (source_meta and source_meta["completed"]):
                    raise ValueError("Карта-образец пока не заполнена")
                now = _now()
                conn.executemany(
                    "INSERT INTO deal_dismantle_cells (deal_id, item_key, qty, packing, note, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(deal_id, item_key) DO UPDATE SET qty=excluded.qty, packing=excluded.packing, note=excluded.note, updated_at=excluded.updated_at",
                    [(deal_id, key, qty, packing, note, now) for key, qty, packing, note in self._dismantle_copy_rows(source, source_cells)],
                )
                # Identity and yard code are destination-specific. Completion is a
                # separate explicit action, so applying a template sends no notification.
                conn.execute(
                    "INSERT INTO deal_dismantle_meta (deal_id, general_note, updated_at, completed, completed_at) VALUES (?, ?, ?, 0, NULL) "
                    "ON CONFLICT(deal_id) DO UPDATE SET general_note=excluded.general_note, updated_at=excluded.updated_at, completed=0, completed_at=NULL",
                    (deal_id, general_note, now),
                )
                conn.execute("UPDATE deals SET updated_at = ? WHERE id = ?", (now, deal_id))
                conn.commit()
            out = self.get_dismantle_map(deal_id)
            assert out is not None
            return out

    def get_dismantle_map(self, deal_id: int) -> DismantleMapOut | None:
        deal = self.get_deal(deal_id)
        if not deal:
            return None
        origin_region = (deal.origin_region or "usa").strip().lower()
        variant = map_variant_for_deal(origin_region, deal.dismantle_yard)
        template = load_dismantle_template_for_deal(origin_region, deal.dismantle_yard)
        with self._lock:
            with self._conn() as conn:
                defaults_row = conn.execute(
                    "SELECT dismantle_template_defaults FROM deals WHERE id = ?", (deal_id,)
                ).fetchone()
                if defaults_row is None:
                    return None
                use_defaults = bool(defaults_row[0])
                meta = conn.execute(
                    "SELECT * FROM deal_dismantle_meta WHERE deal_id = ?",
                    (deal_id,),
                ).fetchone()
                saved = {
                    str(r["item_key"]): r
                    for r in conn.execute(
                        "SELECT item_key, qty, packing, note, updated_at "
                        "FROM deal_dismantle_cells WHERE deal_id = ?",
                        (deal_id,),
                    ).fetchall()
                }

        # Always show deal identity; optional meta.vehicle_label only if explicitly set
        # and different (legacy). Prefer deal title + lot so the make cannot "drift".
        parts: list[str] = []
        if deal.title.strip():
            parts.append(deal.title.strip())
        lot = (deal.lot_number or "").strip()
        if lot and f"Lot#{lot}" not in (deal.title or "") and lot not in (deal.title or ""):
            parts.append(f"Lot#{lot}")
        default_label = " ".join(parts).strip()
        saved_label = (meta["vehicle_label"] if meta else "") or ""
        # Ignore empty / whitespace meta — never let an empty save wipe the deal label
        vehicle_label = saved_label.strip() or default_label
        latest = meta["updated_at"] if meta else None
        for row in saved.values():
            ts = row["updated_at"]
            if ts and (latest is None or ts > latest):
                latest = ts

        completed = False
        completed_at: str | None = None
        general_note = ""
        yard_code = ""
        if meta is not None:
            keys = meta.keys()
            if "completed" in keys:
                completed = bool(int(meta["completed"] or 0))
            if "completed_at" in keys and meta["completed_at"]:
                completed_at = str(meta["completed_at"])
            if "general_note" in keys and meta["general_note"]:
                general_note = str(meta["general_note"] or "")
            if "yard_code" in keys and meta["yard_code"]:
                yard_code = str(meta["yard_code"] or "").strip()

        header_lines = (
            dismantle_header_lines(deal) if variant == "usa_nj" else []
        )

        cols_raw = template.get("columns") or {}
        columns = DismantleMapColumns(
            qty=str(cols_raw.get("qty") or ("Кол" if variant == "uk" else "Снять")),
            qty_hint=cols_raw.get("qtyHint"),
            packing=cols_raw.get("packing"),
            note=str(cols_raw.get("note") or "Примечание"),
            name_en=bool(cols_raw.get("nameEn")),
        )
        qty_choices = [str(x) for x in (template.get("qtyChoices") or []) if str(x).strip()]

        cells: list[DismantleCellOut] = []
        for item in template.get("items") or []:
            key = str(item.get("key") or "")
            if not key:
                continue
            row = saved.get(key)
            default_qty, default_packing, default_note = _dismantle_default_fields(item, use_defaults)
            cells.append(
                DismantleCellOut(
                    key=key,
                    num=item.get("num"),
                    section=str(item.get("section") or ""),
                    name=str(item.get("name") or ""),
                    name_en=str(item.get("nameEn") or ""),
                    qty=str(row["qty"]) if row is not None else default_qty,
                    packing=str(row["packing"]) if row is not None else default_packing,
                    note=str(row["note"]) if row is not None else default_note,
                    is_note_only=bool(item.get("isNoteOnly")),
                )
            )

        return DismantleMapOut(
            deal_id=deal_id,
            title=str(template.get("title") or "Карта разбора"),
            variant=variant,
            origin_region=origin_region if origin_region in ("usa", "uk") else "usa",
            dismantle_yard=deal.dismantle_yard if origin_region != "uk" else "",
            lot_number=deal.lot_number or "",
            vin=deal.vin or "",
            deal_title=deal.title or "",
            vehicle_label=vehicle_label,
            vehicle_header_hint=str(template.get("vehicleHeaderHint") or ""),
            general_note=general_note,
            header_lines=header_lines,
            yard_code=yard_code,
            sections=list(template.get("sections") or []),
            cells=cells,
            columns=columns,
            qty_choices=qty_choices,
            updated_at=latest,
            completed=completed,
            completed_at=completed_at,
            has_saved_content=bool(general_note.strip() or any(cell.key in saved for cell in cells)),
        )

    def patch_dismantle_meta(
        self,
        deal_id: int,
        data: DismantleMetaPatch,
        *,
        allow_unlock: bool = False,
    ) -> DismantleMapOut:
        if self.get_deal(deal_id) is None:
            raise KeyError("deal not found")
        now = _now()
        with self._lock:
            with self._conn() as conn:
                existing = conn.execute(
                    "SELECT * FROM deal_dismantle_meta WHERE deal_id = ?",
                    (deal_id,),
                ).fetchone()
                was_completed = (
                    bool(int(existing["completed"] or 0))
                    if existing and "completed" in existing.keys()
                    else False
                )
                # Client may mark completed once; only manager can unlock / edit after.
                if was_completed and not allow_unlock:
                    if data.completed is False:
                        raise ValueError("map_locked_contact_manager")
                    if (
                        data.vehicle_label is not None
                        or data.general_note is not None
                        or data.yard_code is not None
                    ):
                        raise ValueError("map_locked_contact_manager")

                vehicle_label = (
                    data.vehicle_label.strip()
                    if data.vehicle_label is not None
                    else ((existing["vehicle_label"] if existing else "") or "")
                )
                prev_note = ""
                if existing is not None and "general_note" in existing.keys():
                    prev_note = str(existing["general_note"] or "")
                general_note = (
                    data.general_note.strip()
                    if data.general_note is not None
                    else prev_note
                )
                prev_code = ""
                if existing is not None and "yard_code" in existing.keys():
                    prev_code = str(existing["yard_code"] or "")
                yard_code = (
                    data.yard_code.strip()[:32]
                    if data.yard_code is not None
                    else prev_code
                )
                completed = int(existing["completed"] or 0) if existing and "completed" in existing.keys() else 0
                completed_at = (
                    existing["completed_at"]
                    if existing and "completed_at" in existing.keys()
                    else None
                )
                if data.completed is not None:
                    completed = 1 if data.completed else 0
                    completed_at = now if data.completed else None

                conn.execute(
                    """
                    INSERT INTO deal_dismantle_meta
                      (deal_id, vehicle_label, general_note, yard_code, updated_at, completed, completed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(deal_id) DO UPDATE SET
                      vehicle_label = excluded.vehicle_label,
                      general_note = excluded.general_note,
                      yard_code = excluded.yard_code,
                      updated_at = excluded.updated_at,
                      completed = excluded.completed,
                      completed_at = excluded.completed_at
                    """,
                    (deal_id, vehicle_label, general_note, yard_code, now, completed, completed_at),
                )
                conn.execute(
                    "UPDATE deals SET updated_at = ? WHERE id = ?",
                    (now, deal_id),
                )
                conn.commit()
        out = self.get_dismantle_map(deal_id)
        assert out is not None
        return out

    def patch_dismantle_cell(
        self,
        deal_id: int,
        item_key: str,
        data: DismantleCellPatch,
        *,
        allow_when_completed: bool = False,
    ) -> DismantleCellOut:
        if self.get_deal(deal_id) is None:
            raise KeyError("deal not found")
        # Clients cannot edit after the map is marked completed; managers can.
        with self._lock:
            with self._conn() as conn:
                meta = conn.execute(
                    "SELECT completed FROM deal_dismantle_meta WHERE deal_id = ?",
                    (deal_id,),
                ).fetchone()
                if (
                    meta is not None
                    and "completed" in meta.keys()
                    and int(meta["completed"] or 0)
                    and not allow_when_completed
                ):
                    raise ValueError("map_locked_contact_manager")
        return self._patch_dismantle_cell_inner(deal_id, item_key, data)

    def _patch_dismantle_cell_inner(
        self, deal_id: int, item_key: str, data: DismantleCellPatch
    ) -> DismantleCellOut:
        deal = self.get_deal(deal_id)
        if deal is None:
            raise KeyError("deal not found")
        key = (item_key or "").strip()
        if not key:
            raise ValueError("item_key required")

        template = load_dismantle_template_for_deal(deal.origin_region, deal.dismantle_yard)
        item = next((i for i in (template.get("items") or []) if str(i.get("key")) == key), None)
        if item is None:
            raise KeyError("item not found")

        now = _now()
        with self._lock:
            with self._conn() as conn:
                defaults_row = conn.execute(
                    "SELECT dismantle_template_defaults FROM deals WHERE id = ?", (deal_id,)
                ).fetchone()
                if defaults_row is None:
                    raise KeyError("deal not found")
                use_defaults = bool(defaults_row[0])
                default_qty, default_packing, default_note = _dismantle_default_fields(item, use_defaults)
                existing = conn.execute(
                    "SELECT qty, packing, note FROM deal_dismantle_cells "
                    "WHERE deal_id = ? AND item_key = ?",
                    (deal_id, key),
                ).fetchone()
                qty = (
                    data.qty
                    if data.qty is not None
                    else (existing["qty"] if existing else default_qty)
                )
                packing = (
                    data.packing
                    if data.packing is not None
                    else (existing["packing"] if existing else default_packing)
                )
                note = (
                    data.note
                    if data.note is not None
                    else (existing["note"] if existing else default_note)
                )
                # Update only the fields sent in this request so a slower save
                # of "qty" cannot wipe packing/note written a moment later.
                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO deal_dismantle_cells
                          (deal_id, item_key, qty, packing, note, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (deal_id, key, str(qty), str(packing), str(note), now),
                    )
                else:
                    sets: list[str] = []
                    params: list[str] = []
                    if data.qty is not None:
                        sets.append("qty = ?")
                        params.append(str(data.qty))
                    if data.packing is not None:
                        sets.append("packing = ?")
                        params.append(str(data.packing))
                    if data.note is not None:
                        sets.append("note = ?")
                        params.append(str(data.note))
                    sets.append("updated_at = ?")
                    params.append(now)
                    params.extend([str(deal_id), key])
                    conn.execute(
                        f"UPDATE deal_dismantle_cells SET {', '.join(sets)} "
                        "WHERE deal_id = ? AND item_key = ?",
                        params,
                    )
                # Touch meta timestamp only — never blank out vehicle_label on cell edits
                conn.execute(
                    """
                    INSERT INTO deal_dismantle_meta (deal_id, vehicle_label, updated_at)
                    VALUES (?, '', ?)
                    ON CONFLICT(deal_id) DO UPDATE SET
                      updated_at = excluded.updated_at
                    """,
                    (deal_id, now),
                )
                conn.execute(
                    "UPDATE deals SET updated_at = ? WHERE id = ?",
                    (now, deal_id),
                )
                conn.commit()

        return DismantleCellOut(
            key=key,
            num=item.get("num"),
            section=str(item.get("section") or ""),
            name=str(item.get("name") or ""),
            name_en=str(item.get("nameEn") or ""),
            qty=str(qty),
            packing=str(packing),
            note=str(note),
            is_note_only=bool(item.get("isNoteOnly")),
        )


cabinet_store = CabinetStore()
