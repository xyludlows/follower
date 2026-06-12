import csv
import socket
import subprocess
import time
from pathlib import Path

import psycopg2


KEY = r"C:\Users\Administrator\.ssh\ultramarinuskey.pem"
SERVER = "ubuntu@43.161.214.20"
PORT = 55435

ITEMS = {
    "东方钽业": ["东方钽业"],
    "新金路": ["新金路"],
    "澜起科技": ["澜起科技"],
    "国城矿业": ["国城矿业"],
    "长源东谷": ["长源东谷"],
    "杰瑞股份": ["杰瑞股份", "杰瑞集团"],
    "东山精密": ["东山精密"],
    "ASMPT": ["ASMPT", "ASM PT", "ASM太平洋", "ASM Pacific", "0522.HK", "00522"],
    "精测电子": ["精测电子"],
    "东材科技": ["东材科技"],
    "快克智能": ["快克智能"],
    "国瓷材料": ["国瓷材料"],
}


def wait_port(port: int, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"port {port} did not open")


def start_tunnel() -> subprocess.Popen:
    proc = subprocess.Popen(
        [
            r"C:\Windows\System32\OpenSSH\ssh.exe",
            "-i",
            KEY,
            "-o",
            "ExitOnForwardFailure=yes",
            "-N",
            "-L",
            f"127.0.0.1:{PORT}:localhost:5432",
            SERVER,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    wait_port(PORT)
    return proc


def main() -> int:
    out = Path("outputs/ultra_watchlist_context.csv")
    out.parent.mkdir(parents=True, exist_ok=True)

    tunnel = start_tunnel()
    rows = []
    try:
        conn = psycopg2.connect(
            host="127.0.0.1",
            port=PORT,
            dbname="ultramarinus",
            user="ultramarinus",
            password="Ultramarinus@2026",
            connect_timeout=10,
        )
        cur = conn.cursor()
        cur.execute("SET statement_timeout = '12000ms';")

        for item, terms in ITEMS.items():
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
                WHERE {" OR ".join(conditions)}
                ORDER BY published_date DESC NULLS LAST, id DESC
                LIMIT 80;
            """
            cur.execute(sql, params)
            for row in cur.fetchall():
                content = " ".join(str(row[6]).split())
                rows.append(
                    {
                        "item": item,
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

    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "item",
                "published_date",
                "source_type",
                "title",
                "companies",
                "tags",
                "chunk_index",
                "content",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)

    counts = {}
    for row in rows:
        counts[row["item"]] = counts.get(row["item"], 0) + 1
    for item in ITEMS:
        print(f"{item}: {counts.get(item, 0)}")
    print(out.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
