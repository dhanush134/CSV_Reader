from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
import threading
import time
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from email.parser import BytesParser
from email.policy import default
from pathlib import Path
from urllib.parse import parse_qs, urlparse


APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
PUBLIC_DIR = APP_DIR / "public"
DB_PATH = DATA_DIR / "myntra_feed.sqlite3"
UPLOAD_DIR = DATA_DIR / "uploads"
DEFAULT_CSV_PATH = Path(r"C:\Users\dhanu\Downloads\myntra-cps-in_products_20260616_091413.csv")
PORT = int(os.environ.get("CSV_READER_PORT", "8765"))

PRODUCT_COLUMNS = [
    "applink",
    "available",
    "categoryId",
    "currencyId",
    "custom_label_3",
    "custom_label_4",
    "custom_number_1",
    "description",
    "id",
    "importer_name",
    "internal_label",
    "manufacturer_info",
    "mobile_ios_app_store_id",
    "modified_time",
    "name",
    "oldprice",
    "origin_country",
    "param",
    "picture",
    "price",
    "rating_count",
    "type",
    "url",
    "user_rating",
    "vendor",
    "video",
]

IMPORT_LOCK = threading.Lock()
IMPORT_THREAD: threading.Thread | None = None
UPDATE_LOCK = threading.Lock()
UPDATE_THREAD: threading.Thread | None = None

PRODUCT_TABLE_COLUMNS = {
    "source_row": "INTEGER PRIMARY KEY",
    "product_id": "TEXT",
    "applink": "TEXT",
    "available": "INTEGER",
    "category_id": "TEXT",
    "category_l1": "TEXT",
    "category_l2": "TEXT",
    "category_l3": "TEXT",
    "currency": "TEXT",
    "custom_label_3": "TEXT",
    "custom_label_4": "TEXT",
    "custom_number_1": "REAL",
    "description": "TEXT",
    "importer_name": "TEXT",
    "internal_label": "TEXT",
    "manufacturer_info": "TEXT",
    "mobile_ios_app_store_id": "TEXT",
    "modified_time": "TEXT",
    "name": "TEXT",
    "oldprice": "REAL",
    "origin_country": "TEXT",
    "param": "TEXT",
    "picture": "TEXT",
    "price": "REAL",
    "rating_count": "INTEGER",
    "product_type": "TEXT",
    "url": "TEXT",
    "user_rating": "REAL",
    "vendor": "TEXT",
    "video": "TEXT",
    "discount_pct": "REAL",
    "performance_label": "TEXT",
    "gender": "TEXT",
    "color": "TEXT",
    "updated_time": "TEXT",
}

PRODUCT_DETAIL_COLUMNS = [column for column in PRODUCT_TABLE_COLUMNS if column not in {"source_row", "updated_time"}]
INSERT_COLUMNS = ["source_row", *PRODUCT_DETAIL_COLUMNS, "updated_time"]


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    return conn


def parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    value = value.strip().replace(",", "")
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_int(value: str | None) -> int | None:
    number = parse_float(value)
    return int(number) if number is not None else None


def parse_bool(value: str | None) -> int | None:
    if value is None:
        return None
    value = value.strip().lower()
    if value in {"true", "1", "yes", "y"}:
        return 1
    if value in {"false", "0", "no", "n"}:
        return 0
    return None


def parse_param(param: str | None) -> dict[str, str]:
    result: dict[str, str] = {}
    if not param:
        return result
    for part in param.split("|"):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key and value:
            result[key] = value
    return result


def split_category(category: str | None) -> tuple[str, str, str]:
    parts = [part.strip() for part in (category or "").split("/") if part.strip()]
    return (
        parts[0] if len(parts) > 0 else "",
        parts[1] if len(parts) > 1 else "",
        parts[2] if len(parts) > 2 else "",
    )


def discount_pct(price: float | None, oldprice: float | None) -> float | None:
    if price is None or oldprice is None or oldprice <= 0 or price > oldprice:
        return None
    return round((oldprice - price) * 100 / oldprice, 2)


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS import_status (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            state TEXT NOT NULL,
            csv_path TEXT,
            started_at REAL,
            finished_at REAL,
            rows_imported INTEGER DEFAULT 0,
            bytes_read INTEGER DEFAULT 0,
            total_bytes INTEGER DEFAULT 0,
            message TEXT
        );

        CREATE TABLE IF NOT EXISTS update_status (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            state TEXT NOT NULL,
            csv_path TEXT,
            db_path TEXT,
            started_at REAL,
            finished_at REAL,
            rows_seen INTEGER DEFAULT 0,
            bytes_read INTEGER DEFAULT 0,
            total_bytes INTEGER DEFAULT 0,
            new_products INTEGER DEFAULT 0,
            details_updated INTEGER DEFAULT 0,
            unchanged_touched INTEGER DEFAULT 0,
            message TEXT
        );

        CREATE TABLE IF NOT EXISTS products (
            source_row INTEGER PRIMARY KEY,
            product_id TEXT,
            applink TEXT,
            name TEXT,
            vendor TEXT,
            category_id TEXT,
            category_l1 TEXT,
            category_l2 TEXT,
            category_l3 TEXT,
            available INTEGER,
            currency TEXT,
            custom_label_3 TEXT,
            custom_label_4 TEXT,
            custom_number_1 REAL,
            price REAL,
            oldprice REAL,
            discount_pct REAL,
            user_rating REAL,
            rating_count INTEGER,
            performance_label TEXT,
            internal_label TEXT,
            importer_name TEXT,
            manufacturer_info TEXT,
            mobile_ios_app_store_id TEXT,
            modified_time TEXT,
            origin_country TEXT,
            gender TEXT,
            color TEXT,
            product_type TEXT,
            description TEXT,
            picture TEXT,
            url TEXT,
            param TEXT,
            video TEXT,
            updated_time TEXT
        );
        """
    )
    migrate_products(conn)
    conn.commit()


def migrate_products(conn: sqlite3.Connection) -> None:
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(products)").fetchall()}
    for column, definition in PRODUCT_TABLE_COLUMNS.items():
        if column not in existing and column != "source_row":
            conn.execute(f"ALTER TABLE products ADD COLUMN {column} {definition}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_products_product_id ON products(product_id)")


def reset_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TABLE IF EXISTS products;
        DROP TABLE IF EXISTS product_fts;
        DROP TABLE IF EXISTS import_status;
        """
    )
    init_schema(conn)


def set_status(conn: sqlite3.Connection, **kwargs) -> None:
    fields = {
        "state": "idle",
        "csv_path": None,
        "started_at": None,
        "finished_at": None,
        "rows_imported": 0,
        "bytes_read": 0,
        "total_bytes": 0,
        "message": None,
    }
    fields.update(kwargs)
    columns = ", ".join(fields)
    placeholders = ", ".join("?" for _ in fields)
    updates = ", ".join(f"{key}=excluded.{key}" for key in fields)
    conn.execute(
        f"""
        INSERT INTO import_status (id, {columns})
        VALUES (1, {placeholders})
        ON CONFLICT(id) DO UPDATE SET {updates}
        """,
        list(fields.values()),
    )
    conn.commit()


def set_update_status(conn: sqlite3.Connection, **kwargs) -> None:
    fields = {
        "state": "idle",
        "csv_path": None,
        "db_path": str(DB_PATH),
        "started_at": None,
        "finished_at": None,
        "rows_seen": 0,
        "bytes_read": 0,
        "total_bytes": 0,
        "new_products": 0,
        "details_updated": 0,
        "unchanged_touched": 0,
        "message": None,
    }
    fields.update(kwargs)
    columns = ", ".join(fields)
    placeholders = ", ".join("?" for _ in fields)
    updates = ", ".join(f"{key}=excluded.{key}" for key in fields)
    conn.execute(
        f"""
        INSERT INTO update_status (id, {columns})
        VALUES (1, {placeholders})
        ON CONFLICT(id) DO UPDATE SET {updates}
        """,
        list(fields.values()),
    )
    conn.commit()


def update_status(conn: sqlite3.Connection, **kwargs) -> None:
    assignments = ", ".join(f"{key}=?" for key in kwargs)
    conn.execute(f"UPDATE import_status SET {assignments} WHERE id=1", list(kwargs.values()))
    conn.commit()


def update_product_status(conn: sqlite3.Connection, **kwargs) -> None:
    assignments = ", ".join(f"{key}=?" for key in kwargs)
    conn.execute(f"UPDATE update_status SET {assignments} WHERE id=1", list(kwargs.values()))
    conn.commit()


def ensure_db() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    with connect() as conn:
        init_schema(conn)
        row = conn.execute("SELECT COUNT(*) AS count FROM import_status").fetchone()
        if row["count"] == 0:
            set_status(conn, state="idle", csv_path=str(DEFAULT_CSV_PATH))
        row = conn.execute("SELECT COUNT(*) AS count FROM update_status").fetchone()
        if row["count"] == 0:
            set_update_status(conn, state="idle", message="Choose a CSV file or local path to update products.")


def csv_mapping(header: list[str]) -> tuple[int, dict[str, int]]:
    normalized = {name.strip().lower(): index for index, name in enumerate(header)}
    if all(column.lower() in normalized for column in ("id", "name", "vendor")):
        return len(header), {column: normalized[column.lower()] for column in PRODUCT_COLUMNS if column.lower() in normalized}
    width = len(header) // 2 if header[: len(PRODUCT_COLUMNS)] == PRODUCT_COLUMNS else len(PRODUCT_COLUMNS)
    return width, {column: index for index, column in enumerate(PRODUCT_COLUMNS)}


def product_from_csv_row(row: list[str], mapping: dict[str, int], width: int) -> dict:
    row = (row[:width] + [""] * width)[:width]
    data = {column: row[index].strip() if index < len(row) else "" for column, index in mapping.items()}
    category_l1, category_l2, category_l3 = split_category(data.get("categoryId"))
    params = parse_param(data.get("param"))
    price = parse_float(data.get("price"))
    oldprice = parse_float(data.get("oldprice"))
    custom_label_3 = data.get("custom_label_3") or ""
    return {
        "product_id": data.get("id") or "",
        "applink": data.get("applink") or "",
        "available": parse_bool(data.get("available")),
        "category_id": data.get("categoryId") or "",
        "category_l1": category_l1,
        "category_l2": category_l2,
        "category_l3": category_l3,
        "currency": data.get("currencyId") or "",
        "custom_label_3": custom_label_3,
        "custom_label_4": data.get("custom_label_4") or "",
        "custom_number_1": parse_float(data.get("custom_number_1")),
        "description": data.get("description") or "",
        "importer_name": data.get("importer_name") or "",
        "internal_label": data.get("internal_label") or "",
        "manufacturer_info": data.get("manufacturer_info") or "",
        "mobile_ios_app_store_id": data.get("mobile_ios_app_store_id") or "",
        "modified_time": data.get("modified_time") or "",
        "name": data.get("name") or "",
        "oldprice": oldprice,
        "origin_country": data.get("origin_country") or "",
        "param": data.get("param") or "",
        "picture": data.get("picture") or "",
        "price": price,
        "rating_count": parse_int(data.get("rating_count")),
        "product_type": data.get("type") or "",
        "url": data.get("url") or "",
        "user_rating": parse_float(data.get("user_rating") or custom_label_3),
        "vendor": data.get("vendor") or "",
        "video": data.get("video") or "",
        "discount_pct": discount_pct(price, oldprice),
        "performance_label": data.get("custom_label_4") or "",
        "gender": params.get("gender", ""),
        "color": params.get("color", ""),
    }


def insert_values(source_row: int, product: dict, updated_time: str) -> tuple:
    return tuple([source_row, *[product.get(column) for column in PRODUCT_DETAIL_COLUMNS], updated_time])


def rebuild_fts(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        DROP TABLE IF EXISTS product_fts;
        CREATE VIRTUAL TABLE product_fts USING fts5(
            name,
            vendor,
            category_id,
            description,
            content='products',
            content_rowid='source_row'
        );
        INSERT INTO product_fts(rowid, name, vendor, category_id, description)
        SELECT source_row, name, vendor, category_id, description FROM products;
        """
    )


def import_csv(csv_path: Path) -> None:
    with IMPORT_LOCK:
        DATA_DIR.mkdir(exist_ok=True)
        total_bytes = csv_path.stat().st_size
        with connect() as conn:
            reset_schema(conn)
            set_status(
                conn,
                state="importing",
                csv_path=str(csv_path),
                started_at=time.time(),
                total_bytes=total_bytes,
                message="Reading CSV and building product database...",
            )
            placeholders = ", ".join("?" for _ in INSERT_COLUMNS)
            insert_sql = f"INSERT INTO products ({', '.join(INSERT_COLUMNS)}) VALUES ({placeholders})"
            rows: list[tuple] = []
            last_status_at = time.time()
            source_row = 0
            now_text = time.strftime("%Y-%m-%d %H:%M:%S")
            try:
                with csv_path.open("r", encoding="utf-8-sig", newline="", errors="replace") as handle:
                    reader = csv.reader(handle, delimiter=";", quotechar='"')
                    header = next(reader)
                    width, mapping = csv_mapping(header)
                    for row in reader:
                        source_row += 1
                        product = product_from_csv_row(row, mapping, width)
                        rows.append(insert_values(source_row, product, now_text))
                        if len(rows) >= 5000:
                            conn.executemany(insert_sql, rows)
                            conn.commit()
                            rows.clear()
                        now = time.time()
                        if now - last_status_at > 1:
                            update_status(
                                conn,
                                rows_imported=source_row,
                                bytes_read=min(handle.buffer.tell(), total_bytes),
                                message=f"Imported {source_row:,} products...",
                            )
                            last_status_at = now
                if rows:
                    conn.executemany(insert_sql, rows)
                    conn.commit()

                update_status(conn, rows_imported=source_row, bytes_read=total_bytes, message="Building indexes...")
                conn.executescript(
                    """
                    CREATE INDEX IF NOT EXISTS idx_products_category_l1 ON products(category_l1);
                    CREATE INDEX IF NOT EXISTS idx_products_category_l2 ON products(category_l2);
                    CREATE INDEX IF NOT EXISTS idx_products_category_l3 ON products(category_l3);
                    CREATE INDEX IF NOT EXISTS idx_products_vendor ON products(vendor);
                    CREATE INDEX IF NOT EXISTS idx_products_gender ON products(gender);
                    CREATE INDEX IF NOT EXISTS idx_products_available ON products(available);
                    CREATE INDEX IF NOT EXISTS idx_products_performance ON products(performance_label);
                    CREATE INDEX IF NOT EXISTS idx_products_price ON products(price);
                    CREATE INDEX IF NOT EXISTS idx_products_rating ON products(user_rating);
                    CREATE INDEX IF NOT EXISTS idx_products_discount ON products(discount_pct);
                    """
                )
                rebuild_fts(conn)
                conn.commit()
                update_status(
                    conn,
                    state="ready",
                    finished_at=time.time(),
                    rows_imported=source_row,
                    bytes_read=total_bytes,
                    message=f"Ready. Imported {source_row:,} products.",
                )
            except Exception as exc:
                update_status(conn, state="error", finished_at=time.time(), message=str(exc))
                raise


def start_import(csv_path: Path = DEFAULT_CSV_PATH, force: bool = False) -> bool:
    global IMPORT_THREAD
    ensure_db()
    if not csv_path.exists():
        with connect() as conn:
            update_status(conn, state="error", csv_path=str(csv_path), message=f"CSV not found: {csv_path}")
        return False
    if IMPORT_THREAD and IMPORT_THREAD.is_alive():
        return False
    with connect() as conn:
        count = conn.execute("SELECT COUNT(*) AS count FROM products").fetchone()["count"]
        status = conn.execute("SELECT state FROM import_status WHERE id=1").fetchone()
        if count and status and status["state"] == "ready" and not force:
            return False
    IMPORT_THREAD = threading.Thread(target=import_csv, args=(csv_path,), daemon=True)
    IMPORT_THREAD.start()
    return True


def values_match(column: str, current, incoming) -> bool:
    definition = PRODUCT_TABLE_COLUMNS[column].upper()
    if "TEXT" in definition:
        return (current or "") == (incoming or "")
    if current is None and incoming is None:
        return True
    if current is None or incoming is None:
        return False
    if "REAL" in definition:
        return abs(float(current) - float(incoming)) < 0.000001
    return current == incoming


def product_changed(current: sqlite3.Row, incoming: dict) -> bool:
    return any(not values_match(column, current[column], incoming.get(column)) for column in PRODUCT_DETAIL_COLUMNS)


def update_products_from_csv(csv_path: Path) -> None:
    with UPDATE_LOCK:
        total_bytes = csv_path.stat().st_size
        with connect() as conn:
            set_update_status(
                conn,
                state="updating",
                csv_path=str(csv_path),
                db_path=str(DB_PATH),
                started_at=time.time(),
                total_bytes=total_bytes,
                message="Reading CSV and updating product records...",
            )
            max_row = conn.execute("SELECT COALESCE(MAX(source_row), 0) AS max_row FROM products").fetchone()["max_row"]
            next_source_row = int(max_row) + 1
            update_sql = f"""
                UPDATE products
                SET {", ".join(f"{column}=?" for column in PRODUCT_DETAIL_COLUMNS)}, updated_time=?
                WHERE source_row=?
            """
            touch_sql = "UPDATE products SET updated_time=? WHERE source_row=?"
            placeholders = ", ".join("?" for _ in INSERT_COLUMNS)
            insert_sql = f"INSERT INTO products ({', '.join(INSERT_COLUMNS)}) VALUES ({placeholders})"
            rows_seen = new_products = details_updated = unchanged_touched = skipped = 0
            last_status_at = time.time()
            try:
                with csv_path.open("r", encoding="utf-8-sig", newline="", errors="replace") as handle:
                    reader = csv.reader(handle, delimiter=";", quotechar='"')
                    header = next(reader)
                    width, mapping = csv_mapping(header)
                    for row in reader:
                        rows_seen += 1
                        product = product_from_csv_row(row, mapping, width)
                        product_id = product["product_id"]
                        now_text = time.strftime("%Y-%m-%d %H:%M:%S")
                        if not product_id:
                            skipped += 1
                            continue
                        current = conn.execute(
                            f"SELECT source_row, {', '.join(PRODUCT_DETAIL_COLUMNS)} FROM products WHERE product_id = ? LIMIT 1",
                            [product_id],
                        ).fetchone()
                        if current is None:
                            conn.execute(insert_sql, insert_values(next_source_row, product, now_text))
                            next_source_row += 1
                            new_products += 1
                        elif product_changed(current, product):
                            conn.execute(update_sql, [*[product.get(column) for column in PRODUCT_DETAIL_COLUMNS], now_text, current["source_row"]])
                            details_updated += 1
                        else:
                            conn.execute(touch_sql, [now_text, current["source_row"]])
                            unchanged_touched += 1
                        if rows_seen % 1000 == 0:
                            conn.commit()
                        now = time.time()
                        if now - last_status_at > 1:
                            update_product_status(
                                conn,
                                rows_seen=rows_seen,
                                bytes_read=min(handle.buffer.tell(), total_bytes),
                                new_products=new_products,
                                details_updated=details_updated,
                                unchanged_touched=unchanged_touched,
                                message=f"Checked {rows_seen:,} rows...",
                            )
                            last_status_at = now
                conn.commit()
                update_product_status(
                    conn,
                    rows_seen=rows_seen,
                    bytes_read=total_bytes,
                    new_products=new_products,
                    details_updated=details_updated,
                    unchanged_touched=unchanged_touched,
                    message="Refreshing search index...",
                )
                rebuild_fts(conn)
                conn.commit()
                skipped_text = f" Skipped {skipped:,} rows without product id." if skipped else ""
                update_product_status(
                    conn,
                    state="ready",
                    finished_at=time.time(),
                    rows_seen=rows_seen,
                    bytes_read=total_bytes,
                    new_products=new_products,
                    details_updated=details_updated,
                    unchanged_touched=unchanged_touched,
                    message=(
                        f"Done. Added {new_products:,} new products and updated details for "
                        f"{details_updated:,} products.{skipped_text}"
                    ),
                )
            except Exception as exc:
                update_product_status(conn, state="error", finished_at=time.time(), message=str(exc))
                raise


def start_product_update(csv_path: Path) -> bool:
    global UPDATE_THREAD
    ensure_db()
    if not csv_path.exists():
        with connect() as conn:
            set_update_status(conn, state="error", csv_path=str(csv_path), db_path=str(DB_PATH), message=f"CSV not found: {csv_path}")
        return False
    if UPDATE_THREAD and UPDATE_THREAD.is_alive():
        return False
    UPDATE_THREAD = threading.Thread(target=update_products_from_csv, args=(csv_path,), daemon=True)
    UPDATE_THREAD.start()
    return True


def status_payload() -> dict:
    ensure_db()
    with connect() as conn:
        status = conn.execute("SELECT * FROM import_status WHERE id=1").fetchone()
        products = conn.execute("SELECT COUNT(*) AS count FROM products").fetchone()["count"]
    payload = dict(status) if status else {"state": "idle", "csv_path": str(DEFAULT_CSV_PATH)}
    payload["product_count"] = products
    payload["import_running"] = bool(IMPORT_THREAD and IMPORT_THREAD.is_alive())
    return payload


def update_status_payload() -> dict:
    ensure_db()
    with connect() as conn:
        status = conn.execute("SELECT * FROM update_status WHERE id=1").fetchone()
        products = conn.execute("SELECT COUNT(*) AS count FROM products").fetchone()["count"]
    payload = dict(status) if status else {"state": "idle", "db_path": str(DB_PATH)}
    payload["product_count"] = products
    payload["update_running"] = bool(UPDATE_THREAD and UPDATE_THREAD.is_alive())
    return payload


def fts_query(value: str) -> str:
    tokens = re.findall(r"[\w-]+", value)
    return " ".join(f'"{token}"*' for token in tokens[:8])


def build_filters(params: dict[str, list[str]], include_search: bool = True) -> tuple[list[str], list]:
    clauses: list[str] = []
    values: list = []
    mapping = {
        "category_l1": "p.category_l1",
        "category_l2": "p.category_l2",
        "category_l3": "p.category_l3",
        "vendor": "p.vendor",
        "gender": "p.gender",
        "performance": "p.performance_label",
        "available": "p.available",
    }
    for key, column in mapping.items():
        value = first(params, key)
        if value not in {None, ""}:
            clauses.append(f"{column} = ?")
            values.append(int(value) if key == "available" else value)
    ranges = {
        "min_price": ("p.price >= ?", float),
        "max_price": ("p.price <= ?", float),
        "min_rating": ("p.user_rating >= ?", float),
        "min_discount": ("p.discount_pct >= ?", float),
    }
    for key, (clause, caster) in ranges.items():
        value = first(params, key)
        if value not in {None, ""}:
            try:
                clauses.append(clause)
                values.append(caster(value))
            except ValueError:
                pass
    search = first(params, "q")
    if include_search and search:
        query = fts_query(search)
        if query:
            clauses.append("p.source_row IN (SELECT rowid FROM product_fts WHERE product_fts MATCH ?)")
            values.append(query)
    return clauses, values


def first(params: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    values = params.get(key)
    return values[0] if values else default


def query_products(params: dict[str, list[str]]) -> dict:
    page = max(parse_int(first(params, "page", "1")) or 1, 1)
    page_size = min(max(parse_int(first(params, "page_size", "50")) or 50, 10), 200)
    offset = (page - 1) * page_size
    sort = first(params, "sort", "rating_desc")
    sort_map = {
        "rating_desc": "p.user_rating DESC, p.rating_count DESC",
        "price_asc": "p.price ASC",
        "price_desc": "p.price DESC",
        "discount_desc": "p.discount_pct DESC",
        "ratings_count_desc": "p.rating_count DESC",
        "name_asc": "p.name COLLATE NOCASE ASC",
    }
    order_by = sort_map.get(sort or "", sort_map["rating_desc"])
    clauses, values = build_filters(params)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS count FROM products p {where}", values).fetchone()["count"]
        rows = conn.execute(
            f"""
            SELECT source_row, product_id, name, vendor, category_id, category_l1, category_l2,
                   category_l3, available, currency, price, oldprice, discount_pct, user_rating,
                   rating_count, performance_label, internal_label, modified_time, gender, color,
                   picture, url
            FROM products p
            {where}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            values + [page_size, offset],
        ).fetchall()
    return {
        "page": page,
        "page_size": page_size,
        "total": total,
        "items": [dict(row) for row in rows],
    }


def grouped(conn: sqlite3.Connection, column: str, params: dict[str, list[str]], limit: int = 50) -> list[dict]:
    clauses, values = build_filters(params)
    clauses.append(f"{column} IS NOT NULL")
    clauses.append(f"{column} != ''")
    where = "WHERE " + " AND ".join(clauses)
    rows = conn.execute(
        f"""
        SELECT {column} AS value, COUNT(*) AS count,
               AVG(price) AS avg_price, AVG(user_rating) AS avg_rating,
               AVG(discount_pct) AS avg_discount
        FROM products p
        {where}
        GROUP BY {column}
        ORDER BY count DESC
        LIMIT ?
        """,
        values + [limit],
    ).fetchall()
    return [dict(row) for row in rows]


def query_facets(params: dict[str, list[str]]) -> dict:
    with connect() as conn:
        clauses, values = build_filters(params)
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        summary = conn.execute(
            f"""
            SELECT COUNT(*) AS products,
                   COUNT(DISTINCT vendor) AS vendors,
                   COUNT(DISTINCT category_l1) AS departments,
                   AVG(price) AS avg_price,
                   AVG(user_rating) AS avg_rating,
                   AVG(discount_pct) AS avg_discount,
                   SUM(CASE WHEN available = 1 THEN 1 ELSE 0 END) AS available_count
            FROM products p
            {where}
            """,
            values,
        ).fetchone()
        return {
            "summary": dict(summary),
            "category_l1": grouped(conn, "p.category_l1", params, 30),
            "category_l2": grouped(conn, "p.category_l2", params, 40),
            "category_l3": grouped(conn, "p.category_l3", params, 40),
            "vendor": grouped(conn, "p.vendor", params, 40),
            "gender": grouped(conn, "p.gender", params, 20),
            "performance": grouped(conn, "p.performance_label", params, 20),
        }


def product_detail(row_id: int) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM products WHERE source_row = ?", [row_id]).fetchone()
    return dict(row) if row else None


def parse_update_request(headers, body: bytes) -> Path:
    content_type = headers.get("Content-Type", "")
    if content_type.startswith("application/json"):
        payload = json.loads(body.decode("utf-8") or "{}")
        csv_path = payload.get("csv_path", "").strip()
        if not csv_path:
            raise ValueError("Enter a CSV path or upload a CSV file.")
        return Path(csv_path)

    if content_type.startswith("multipart/form-data"):
        raw = (
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
            + body
        )
        message = BytesParser(policy=default).parsebytes(raw)
        csv_path = ""
        uploaded_file: tuple[str, bytes] | None = None
        for part in message.iter_parts():
            disposition = part.get("Content-Disposition", "")
            name = part.get_param("name", header="Content-Disposition")
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if disposition and name == "csv_path":
                csv_path = payload.decode("utf-8", errors="replace").strip()
            elif disposition and name == "csv_file" and filename and payload:
                uploaded_file = (Path(filename).name, payload)
        if uploaded_file:
            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            filename, payload = uploaded_file
            safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename) or "products.csv"
            destination = UPLOAD_DIR / f"{int(time.time())}_{safe_name}"
            destination.write_bytes(payload)
            return destination
        if csv_path:
            return Path(csv_path)
    raise ValueError("Enter a CSV path or upload a CSV file.")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PUBLIC_DIR), **kwargs)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, payload, status=HTTPStatus.OK) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        try:
            if parsed.path == "/api/status":
                self.send_json(status_payload())
            elif parsed.path == "/api/update-status":
                self.send_json(update_status_payload())
            elif parsed.path == "/api/products":
                self.send_json(query_products(params))
            elif parsed.path == "/api/facets":
                self.send_json(query_facets(params))
            elif parsed.path.startswith("/api/product/"):
                row_id = int(parsed.path.rsplit("/", 1)[-1])
                payload = product_detail(row_id)
                if payload:
                    self.send_json(payload)
                else:
                    self.send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            else:
                super().do_GET()
        except Exception as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/reimport":
            started = start_import(DEFAULT_CSV_PATH, force=True)
            self.send_json({"started": started, "status": status_payload()})
        elif parsed.path == "/api/update-products":
            try:
                content_length = int(self.headers.get("Content-Length", "0"))
                csv_path = parse_update_request(self.headers, self.rfile.read(content_length))
                started = start_product_update(csv_path)
                self.send_json({"started": started, "status": update_status_payload()})
            except Exception as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        else:
            self.send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)


def main() -> None:
    ensure_db()
    start_import(DEFAULT_CSV_PATH)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Myntra CSV Explorer running at http://127.0.0.1:{PORT}")
    print(f"CSV source: {DEFAULT_CSV_PATH}")
    print(f"Database: {DB_PATH}")
    server.serve_forever()


if __name__ == "__main__":
    main()
