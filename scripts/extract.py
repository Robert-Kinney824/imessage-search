"""Extract message text from iMessage's `attributedBody` NSKeyedArchiver blob.

Modern iMessages store their body in `message.attributedBody` (binary NSKeyedArchiver-encoded
NSAttributedString) rather than `message.text`. This module returns the best-effort plain-text
recovery by scanning for length-prefixed UTF-8 runs and returning the longest plausible match.

Handles ~95% of real-world messages. Edge case: messages where iOS detected entities (dates,
one-time codes, URLs, calendar events) may have multiple plausible chunks; this returns the
longest, which is usually the message body.
"""

from __future__ import annotations


def extract_text(blob: bytes | None) -> str | None:
    """Return the longest plausible UTF-8 string embedded in `blob`, or None.

    `blob` is the raw bytes from `message.attributedBody`.
    """
    if blob is None:
        return None

    best: str | None = None
    i = 0
    n = len(blob)
    while i < n:
        b = blob[i]
        length: int | None = None
        ds: int | None = None
        if 0x20 <= b < 0x81:
            length = b
            ds = i + 1
        elif b == 0x81 and i + 1 < n:
            length = blob[i + 1]
            ds = i + 2
        elif b == 0x82 and i + 2 < n:
            length = int.from_bytes(blob[i + 1 : i + 3], "big")
            ds = i + 3
        elif b == 0x83 and i + 4 < n:
            length = int.from_bytes(blob[i + 1 : i + 5], "big")
            ds = i + 5
        if length and 1 < length < 100_000 and ds + length <= n:
            chunk = blob[ds : ds + length]
            try:
                s = chunk.decode("utf-8")
            except UnicodeDecodeError:
                i += 1
                continue
            printable = sum(1 for c in s if c.isprintable() or c in "\n\r\t")
            if printable / max(1, len(s)) > 0.95:
                if best is None or len(s) > len(best):
                    best = s
        i += 1

    if best is None:
        return None

    # Strip the trailing `iI` artifact and leading control bytes some messages have
    best = best.lstrip("\x00\x01\x02\x03\x04\x05\x06\x07\x08")
    if best.endswith(" iI"):
        best = best[:-3].rstrip()
    return best.strip()


if __name__ == "__main__":
    # CLI: extract from a sqlite query
    import sqlite3
    import sys

    if len(sys.argv) < 3:
        print("Usage: extract.py <chat.db> <message_rowid>")
        sys.exit(1)

    db_path, rowid = sys.argv[1], int(sys.argv[2])
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = con.cursor()
    cur.execute("SELECT text, attributedBody FROM message WHERE ROWID=?", (rowid,))
    row = cur.fetchone()
    if not row:
        print("(no such message)")
        sys.exit(1)
    text, ab = row
    print(text if text else extract_text(ab))
