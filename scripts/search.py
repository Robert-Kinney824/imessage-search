"""Full iMessage search CLI: contact + keywords [+ date range] → quoted hits.

Usage:
    python3 search.py "John Michael Kinney" "record"
    python3 search.py "Bill Nelson" "retainer Latham" --from 2025-05-01 --to 2025-06-01
    python3 search.py "Adam" --thread          # pull full thread, no keyword filter
    python3 search.py --all "Latham"           # search ALL chats for the keyword

Requires the host-side mounts:
    ~/Library/Messages          (chat.db)
    ~/Library/AddressBook       (mirror of ~/Library/Application Support/AddressBook)
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sqlite3
import sys
from pathlib import Path

# Local imports — same directory
sys.path.insert(0, str(Path(__file__).parent))
from extract import extract_text  # noqa: E402
from resolve import find_contacts_db, resolve_contact, default_mount_path as ab_default_mount  # noqa: E402


def chat_db_path() -> str:
    return str(Path.home() / "Library" / "Messages" / "chat.db")


def to_apple_ns(dt: datetime.datetime) -> int:
    return int((dt - datetime.datetime(2001, 1, 1)).total_seconds() * 1_000_000_000)


def get_handle_ids(chat_db: str, identifiers: list[str]) -> list[int]:
    if not identifiers:
        return []
    con = sqlite3.connect(f"file:{chat_db}?mode=ro", uri=True)
    cur = con.cursor()
    # Match phones with multiple format variants (`+15125550100` and `+1 (512) 555-0100`)
    cur.execute("SELECT ROWID, id FROM handle")
    rows = cur.fetchall()
    norm_targets = {re.sub(r"\D", "", t).lstrip("0") for t in identifiers if t}
    norm_targets |= {t.lower() for t in identifiers if t and "@" in t}
    matched: list[int] = []
    for rowid, hid in rows:
        if not hid:
            continue
        if "@" in hid:
            if hid.lower() in norm_targets:
                matched.append(rowid)
        else:
            n = re.sub(r"\D", "", hid).lstrip("0")
            if n in norm_targets:
                matched.append(rowid)
    return matched


def get_chats(chat_db: str, handle_ids: list[int]) -> list[int]:
    if not handle_ids:
        return []
    con = sqlite3.connect(f"file:{chat_db}?mode=ro", uri=True)
    cur = con.cursor()
    placeholders = ",".join("?" * len(handle_ids))
    cur.execute(
        f"SELECT DISTINCT chat_id FROM chat_handle_join WHERE handle_id IN ({placeholders})",
        handle_ids,
    )
    return [r[0] for r in cur.fetchall()]


def search_chats(
    chat_db: str,
    chat_ids: list[int] | None,
    date_range: tuple[datetime.datetime, datetime.datetime] | None = None,
    keywords: list[str] | None = None,
):
    """Yield (timestamp_str, is_from_me, sender_handle, chat_id, body)."""
    con = sqlite3.connect(f"file:{chat_db}?mode=ro", uri=True)
    cur = con.cursor()
    sql = (
        "SELECT m.ROWID, "
        "datetime(m.date/1000000000 + 978307200, 'unixepoch', 'localtime') AS ts, "
        "m.is_from_me, h.id AS sender, cmj.chat_id, m.text, m.attributedBody "
        "FROM message m "
        "JOIN chat_message_join cmj ON cmj.message_id = m.ROWID "
        "LEFT JOIN handle h ON h.ROWID = m.handle_id "
        "WHERE 1=1"
    )
    params: list = []
    if chat_ids:
        sql += f" AND cmj.chat_id IN ({','.join('?' * len(chat_ids))})"
        params += chat_ids
    if date_range:
        sql += " AND m.date BETWEEN ? AND ?"
        params += [to_apple_ns(date_range[0]), to_apple_ns(date_range[1])]
    sql += " ORDER BY m.date"

    cur.execute(sql, params)
    for _rowid, ts, fromme, sender, chat_id, text, ab in cur:
        body = text if text else extract_text(ab)
        if not body:
            continue
        if keywords:
            body_l = body.lower()
            if not all(k.lower() in body_l for k in keywords):
                continue
        yield (ts, bool(fromme), sender, chat_id, body)


def format_hit(ts: str, is_from_me: bool, sender: str | None, chat_id: int, body: str, contact_name: str | None = None) -> str:
    if is_from_me:
        d = "ME"
    elif contact_name:
        d = contact_name
    else:
        d = sender or "?"
    body = body.replace("\n", "\n    ")
    return f"[{ts}] (chat {chat_id}) {d}: {body}"


def parse_date(s: str | None) -> datetime.datetime | None:
    if not s:
        return None
    return datetime.datetime.strptime(s, "%Y-%m-%d")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Search iMessage history with full-text precision.")
    p.add_argument("name_or_keywords", nargs="?", help="Contact name (default) or, with --all, search keywords")
    p.add_argument("keywords", nargs="?", help="Space-separated keywords (all must match)")
    p.add_argument("--from", dest="dfrom", help="Start date (YYYY-MM-DD)")
    p.add_argument("--to", dest="dto", help="End date (YYYY-MM-DD)")
    p.add_argument("--thread", action="store_true", help="Pull the entire thread (no keyword filter)")
    p.add_argument("--all", action="store_true", help="Search ALL chats, not a specific contact (first arg becomes keywords)")
    p.add_argument("--limit", type=int, default=500, help="Max hits to print (default 500)")
    p.add_argument("--addressbook", default=ab_default_mount(), help="Address Book mount path")
    p.add_argument("--chatdb", default=chat_db_path(), help="chat.db path")
    args = p.parse_args(argv)

    if args.all:
        if not args.name_or_keywords:
            p.error("--all requires keywords as the first argument")
        keywords = args.name_or_keywords.split()
        chat_ids = None
        contact_name = None
    else:
        if not args.name_or_keywords:
            p.error("contact name required (or pass --all)")
        ab_db = find_contacts_db(args.addressbook)
        if not ab_db:
            p.error(f"AddressBook DB not found under {args.addressbook}")
        matches = resolve_contact(ab_db, args.name_or_keywords)
        if not matches:
            print(f"No contact match for '{args.name_or_keywords}'", file=sys.stderr)
            return 1
        if len(matches) > 1:
            print(f"Multiple matches for '{args.name_or_keywords}':", file=sys.stderr)
            for m in matches:
                print(f"  - {m['name']}: {', '.join(m['phones'])} {', '.join(m['emails'])}", file=sys.stderr)
            print("Refine the name and try again.", file=sys.stderr)
            return 1
        contact = matches[0]
        contact_name = contact["name"]
        identifiers = contact["phones"] + contact["emails"]
        handle_ids = get_handle_ids(args.chatdb, identifiers)
        if not handle_ids:
            print(f"No iMessage handles found for {contact_name} (identifiers: {identifiers})", file=sys.stderr)
            return 1
        chat_ids = get_chats(args.chatdb, handle_ids)
        if not chat_ids:
            print(f"No chats found with {contact_name}", file=sys.stderr)
            return 1
        if args.thread:
            keywords = []
        else:
            keywords = (args.keywords or "").split()

    date_range = None
    if args.dfrom or args.dto:
        dfrom = parse_date(args.dfrom) or datetime.datetime(2001, 1, 1)
        dto = parse_date(args.dto) or datetime.datetime(2100, 1, 1)
        # Make `--to YYYY-MM-DD` inclusive of that day
        dto = dto.replace(hour=23, minute=59, second=59)
        date_range = (dfrom, dto)

    printed = 0
    for ts, fromme, sender, chat_id, body in search_chats(args.chatdb, chat_ids, date_range, keywords or None):
        if printed >= args.limit:
            print(f"… (limit {args.limit} reached)")
            break
        print(format_hit(ts, fromme, sender, chat_id, body, contact_name))
        printed += 1
    if printed == 0:
        print("(no hits)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
