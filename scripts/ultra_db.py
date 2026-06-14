import socket
import subprocess
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import psycopg2


DEFAULT_KEY = r"C:\Users\admin\.ssh\ultramarinuskey.pem"
DEFAULT_SERVER = "ubuntu@43.161.214.20"
DEFAULT_LOCAL_PORT = 55440
DEFAULT_DBNAME = "ultramarinus"
DEFAULT_USER = "ultramarinus"
DEFAULT_PASSWORD = "Ultramarinus@2026"


def _wait_port(port: int, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"port {port} did not open")


def start_tunnel(
    key: str = DEFAULT_KEY,
    server: str = DEFAULT_SERVER,
    local_port: int = DEFAULT_LOCAL_PORT,
) -> subprocess.Popen:
    proc = subprocess.Popen(
        [
            r"C:\Windows\System32\OpenSSH\ssh.exe",
            "-i",
            key,
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ConnectTimeout=10",
            "-N",
            "-L",
            f"127.0.0.1:{local_port}:localhost:5432",
            server,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        _wait_port(local_port)
    except RuntimeError:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        stderr = proc.stderr.read(500) if proc.stderr else ""
        raise RuntimeError(f"SSH tunnel failed on port {local_port}: {stderr.strip()}")
    return proc


def _build_conditions(terms: list[str]) -> tuple[list[str], list[str]]:
    conditions = []
    params = []
    for term in terms:
        like = f"%{term}%"
        conditions.extend(
            [
                "content ILIKE %s",
                "title ILIKE %s",
                "array_to_string(companies, ',') ILIKE %s",
                "array_to_string(tags, ',') ILIKE %s",
            ]
        )
        params.extend([like, like, like, like])
    return conditions, params


def query_chunks(
    terms: list[str],
    start_date: date | None = None,
    end_date: date | None = None,
    limit: int = 80,
    local_port: int = DEFAULT_LOCAL_PORT,
) -> list[dict[str, Any]]:
    """Query ultramarinus document_chunks via SSH tunnel.

    Returns list of dicts with keys:
        published_date, source_type, title, companies, tags, chunk_index, content
    """
    if not terms:
        return []
    tunnel = start_tunnel(local_port=local_port)
    rows: list[dict[str, Any]] = []
    try:
        conn = psycopg2.connect(
            host="127.0.0.1",
            port=local_port,
            dbname=DEFAULT_DBNAME,
            user=DEFAULT_USER,
            password=DEFAULT_PASSWORD,
            connect_timeout=10,
        )
        cur = conn.cursor()
        cur.execute("SET statement_timeout = '12000ms';")

        conditions, params = _build_conditions(terms)
        date_filters = []
        if start_date:
            date_filters.append("published_date >= %s")
            params.append(start_date.isoformat())
        if end_date:
            date_filters.append("published_date <= %s")
            params.append(end_date.isoformat())

        where_clause = " OR ".join(conditions)
        if date_filters:
            where_clause = f"({where_clause}) AND " + " AND ".join(date_filters)

        sql = f"""
            SELECT
              COALESCE(published_date::text, '') AS published_date,
              COALESCE(source_type, '') AS source_type,
              COALESCE(title, '') AS title,
              COALESCE(array_to_string(companies, ','), '') AS companies,
              COALESCE(array_to_string(tags, ','), '') AS tags,
              chunk_index,
              content
            FROM document_chunks
            WHERE {where_clause}
            ORDER BY published_date DESC NULLS LAST, id DESC
            LIMIT %s;
        """
        params.append(limit)
        cur.execute(sql, params)
        for row in cur.fetchall():
            content = " ".join(str(row[6]).split())
            rows.append(
                {
                    "published_date": row[0],
                    "source_type": row[1],
                    "title": row[2],
                    "companies": row[3],
                    "tags": row[4],
                    "chunk_index": row[5],
                    "content": content[:1400],
                }
            )
        cur.close()
        conn.close()
    finally:
        tunnel.terminate()
        try:
            tunnel.wait(timeout=3)
        except subprocess.TimeoutExpired:
            tunnel.kill()
    return rows


def query_all_watchlist_items(
    items: list[dict[str, Any]],
    start_date: date | None = None,
    end_date: date | None = None,
    limit_per_item: int = 80,
    local_port: int = DEFAULT_LOCAL_PORT,
) -> dict[str, list[dict[str, Any]]]:
    """Query chunks for multiple watchlist items.

    `items` should be list of dicts with at least 'name' and 'aliases' keys.
    Returns {name: [chunks]}.
    """
    results: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        name = str(item.get("name") or "").strip()
        aliases = item.get("aliases") or []
        terms = [name] + [a for a in aliases if a and a != name]
        chunks = query_chunks(
            terms,
            start_date=start_date,
            end_date=end_date,
            limit=limit_per_item,
            local_port=local_port,
        )
        if chunks:
            results[name] = chunks
    return results
