"""Resolve a contact name to phone numbers and emails via the macOS Address Book.

Assumes the live AddressBook folder has been mirrored to `~/Library/AddressBook`
(see README — Cowork's mount system refuses to mount `~/Library/Application Support`).

Usage:
    python3 resolve.py "John Michael Kinney"
"""

from __future__ import annotations

import glob
import os
import re
import sqlite3
import sys
from pathlib import Path


def find_contacts_db(mount_path: str | os.PathLike[str]) -> str | None:
    """Return the path to the largest AddressBook-v22.abcddb under the mount.

    The biggest file is typically iCloud Contacts. Falls back to the root-level
    DB or any other source.
    """
    mount = str(mount_path)
    candidates: list[str] = []
    candidates += glob.glob(os.path.join(mount, "Sources", "*", "AddressBook-v22.abcddb"))
    root_db = os.path.join(mount, "AddressBook-v22.abcddb")
    if os.path.exists(root_db):
        candidates.append(root_db)
    candidates = [p for p in candidates if os.path.exists(p)]
    if not candidates:
        return None
    candidates.sort(key=lambda p: -os.path.getsize(p))
    return candidates[0]


def normalize_phone(s: str | None) -> str:
    """Convert any phone format to canonical E.164-ish form for chat.db matching.

    AddressBook stores `+1 (512) 657-2987`. chat.db's `handle` table stores `+15126572987`.
    """
    if not s:
        return ""
    s = s.strip()
    digits = re.sub(r"\D", "", s)
    if not digits:
        return ""
    if s.startswith("+") or len(digits) > 10:
        return "+" + digits
    return digits


def resolve_contact(db: str, name: str) -> list[dict]:
    """Return matching contacts as [{name, phones[], emails[]}].

    Matching is case-insensitive substring on the combined first+last+nick+org.
    All space-separated parts of `name` must appear somewhere in the candidate.
    """
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cur = con.cursor()
    parts = [p for p in name.split() if p]
    if not parts:
        return []

    # Broad initial filter: any part matches any name field
    where = " OR ".join(
        ["r.ZFIRSTNAME LIKE ? OR r.ZLASTNAME LIKE ? OR r.ZNICKNAME LIKE ? OR r.ZORGANIZATION LIKE ?"]
        * len(parts)
    )
    params: list[str] = []
    for p in parts:
        wild = f"%{p}%"
        params += [wild, wild, wild, wild]

    cur.execute(
        f"""
        SELECT r.Z_PK,
               COALESCE(r.ZFIRSTNAME, '') AS first,
               COALESCE(r.ZLASTNAME, '')  AS last,
               r.ZNICKNAME,
               r.ZORGANIZATION
        FROM ZABCDRECORD r
        WHERE {where}
        """,
        params,
    )

    # Build per-part regexes with word boundaries — "Bill" matches "Bill" but not "Billings"
    part_patterns = [re.compile(rf"\b{re.escape(p)}\b", re.IGNORECASE) for p in parts]

    seen: set[tuple[str, tuple[str, ...], tuple[str, ...]]] = set()
    results: list[dict] = []
    for pk, first, last, nick, org in cur.fetchall():
        haystack = " ".join(filter(None, [first, last, nick, org]))
        if not all(pat.search(haystack) for pat in part_patterns):
            continue

        cur.execute("SELECT ZFULLNUMBER FROM ZABCDPHONENUMBER WHERE ZOWNER=?", (pk,))
        phones = tuple(sorted({normalize_phone(r[0]) for r in cur.fetchall() if r[0]}))

        cur.execute("SELECT ZADDRESS FROM ZABCDEMAILADDRESS WHERE ZOWNER=?", (pk,))
        emails = tuple(sorted({r[0].lower() for r in cur.fetchall() if r[0]}))

        if not phones and not emails:
            continue

        full_name = " ".join(p for p in [first, last] if p).strip()
        # Dedupe contacts that have the same name + same handle set (same human, two cards)
        key = (full_name.lower(), phones, emails)
        if key in seen:
            continue
        seen.add(key)

        results.append(
            {
                "name": full_name,
                "phones": list(phones),
                "emails": list(emails),
            }
        )

    # Also coalesce records with the same name when one is a strict subset of the other's handles
    coalesced: list[dict] = []
    for m in results:
        absorbed = False
        for c in coalesced:
            if c["name"].lower() == m["name"].lower():
                pa, pb = set(c["phones"]), set(m["phones"])
                ea, eb = set(c["emails"]), set(m["emails"])
                if pa <= pb and ea <= eb:
                    c["phones"] = sorted(pb)
                    c["emails"] = sorted(eb)
                    absorbed = True
                    break
                if pb <= pa and eb <= ea:
                    absorbed = True
                    break
        if not absorbed:
            coalesced.append(m)
    return coalesced


def default_mount_path() -> str:
    return str(Path.home() / "Library" / "AddressBook")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print('Usage: resolve.py "<contact name>" [mount_path]')
        sys.exit(1)
    name = sys.argv[1]
    mount = sys.argv[2] if len(sys.argv) > 2 else default_mount_path()

    db = find_contacts_db(mount)
    if not db:
        print(f"No AddressBook-v22.abcddb found under {mount}")
        sys.exit(1)

    matches = resolve_contact(db, name)
    if not matches:
        print(f"No matches for '{name}'")
        sys.exit(0)
    for m in matches:
        print(f"{m['name']}")
        for p in m["phones"]:
            print(f"  phone: {p}")
        for e in m["emails"]:
            print(f"  email: {e}")
