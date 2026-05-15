---
name: imessage-search
description: Search the user's iMessage history for evidence — pull threads by contact name, find messages by keyword across all threads, or reconstruct what was said about a topic over a date range. Use whenever the user asks "what did I say to X about Y," "find messages from N about M," "when did I discuss Z with W," "pull all my texts with X," "anything about X across my messages," "what did I tell N about M," "did N text me about M," or any similar phrasing about searching, reading, or analyzing their personal iMessage history. macOS only.
---

# iMessage Search

This skill lets Claude search the user's iMessage history with full-text precision: resolve a contact by name → pull the relevant chat → search the message body → return verbatim quotes with timestamps and clear sender attribution. For long threads, it chunks across parallel agents.

## When to use

Trigger on natural language about searching, reading, or reconstructing iMessage conversations:

- "Search my texts with Bill about the retainer."
- "What did I say to John about recording?"
- "Find anything I told Sarah about the Aspen trip."
- "Anything about Latham across my texts."
- "When did I last talk to Adam Hakki?"
- "Reconstruct my conversation with Austin Elam over the last month."

Do **not** trigger for: sending messages (use the iMessage MCP `send_imessage` tool directly), reading unread messages (use `get_unread_imessages`), or quick reads of a known contact's last N messages (use `read_imessages` directly).

## Setup (one-time)

Before this skill works, the user must:

1. **Grant Full Disk Access** to the parent app (Claude / Cowork) in System Settings → Privacy & Security → Full Disk Access. This is what unlocks `~/Library/Messages/chat.db`.

2. **Create an Address Book mirror** that Cowork can mount (Application Support is a protected mount path, so the live AddressBook folder can't be mounted directly). In Terminal, run:

   ```bash
   cp -R ~/Library/Application\ Support/AddressBook ~/Library/AddressBook
   ```

   Re-run this whenever contacts have changed materially since last refresh.

If either step is missing, the skill should detect it (mount failures, empty contact lookups) and surface clear instructions rather than producing silent partial results.

## Workflow

### Step 1: Ensure mounts

Request both mounts. They're idempotent — repeated requests just return the already-connected state.

```
mcp__cowork__request_cowork_directory(path="/Users/<user>/Library/Messages")
mcp__cowork__request_cowork_directory(path="/Users/<user>/Library/AddressBook")
```

If either fails with "protected host location," tell the user to (re)create the AddressBook mirror per Setup step 2.

### Step 2: Resolve the contact

If the user gave a name (not a phone/email), look it up in the iCloud Contacts DB (the largest `AddressBook-v22.abcddb` under `Sources/`, by file size):

```python
import sqlite3, os, glob, re

def find_contacts_db(mount_path):
    """Return path to the largest AddressBook-v22.abcddb (= iCloud), falling back to others."""
    candidates = glob.glob(os.path.join(mount_path, "Sources", "*", "AddressBook-v22.abcddb"))
    candidates += [os.path.join(mount_path, "AddressBook-v22.abcddb")]
    candidates = [p for p in candidates if os.path.exists(p)]
    candidates.sort(key=lambda p: -os.path.getsize(p))
    return candidates[0] if candidates else None

def resolve_contact(db, name):
    """Return list of (full_name, phones[], emails[]) matching name (case-insensitive substring)."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cur = con.cursor()
    parts = name.split()
    where = " OR ".join([f"r.ZFIRSTNAME LIKE ? OR r.ZLASTNAME LIKE ? OR r.ZNICKNAME LIKE ?" for _ in parts])
    params = []
    for p in parts:
        params += [f"%{p}%", f"%{p}%", f"%{p}%"]
    cur.execute(f"""
        SELECT r.Z_PK, COALESCE(r.ZFIRSTNAME,'')||' '||COALESCE(r.ZLASTNAME,'') AS full,
               r.ZNICKNAME, r.ZORGANIZATION
        FROM ZABCDRECORD r
        WHERE {where}
    """, params)
    results = []
    for pk, full, nick, org in cur.fetchall():
        # Score: require ALL name parts to appear somewhere in full+nick+org
        hay = " ".join(filter(None, [full, nick, org])).lower()
        if not all(p.lower() in hay for p in parts): continue
        cur.execute("SELECT ZFULLNUMBER FROM ZABCDPHONENUMBER WHERE ZOWNER=?", (pk,))
        phones = [normalize_phone(r[0]) for r in cur.fetchall() if r[0]]
        cur.execute("SELECT ZADDRESS FROM ZABCDEMAILADDRESS WHERE ZOWNER=?", (pk,))
        emails = [r[0].lower() for r in cur.fetchall() if r[0]]
        results.append({"name": full.strip(), "phones": phones, "emails": emails})
    return results

def normalize_phone(s):
    """Strip everything except digits and leading +. AddressBook stores '+1 (512) 657-2987'; chat.db stores '+15126572987'."""
    if not s: return ""
    s = s.strip()
    digits = re.sub(r"\D", "", s)
    if s.startswith("+") or len(digits) > 10:
        return "+" + digits
    return digits
```

If the lookup returns multiple people, present the matches to the user and ask which one. If zero matches, fall back to asking the user for a phone/email directly.

### Step 3: Find the contact's chats and pull messages

In `chat.db`, the `handle` table stores phone/email IDs (multiple rows per identifier — one per service). Get all `handle.ROWID`s for the contact's identifiers:

```python
def get_handle_ids(chat_db, identifiers):
    """identifiers = list of phones (E.164) and/or emails. Returns list of handle ROWIDs."""
    con = sqlite3.connect(f"file:{chat_db}?mode=ro", uri=True)
    cur = con.cursor()
    placeholders = ",".join("?" * len(identifiers))
    cur.execute(f"SELECT ROWID FROM handle WHERE id IN ({placeholders})", identifiers)
    return [r[0] for r in cur.fetchall()]

def get_chats(chat_db, handle_ids):
    """Return list of chat_id where the contact is a participant."""
    con = sqlite3.connect(f"file:{chat_db}?mode=ro", uri=True)
    cur = con.cursor()
    placeholders = ",".join("?" * len(handle_ids))
    cur.execute(f"SELECT DISTINCT chat_id FROM chat_handle_join WHERE handle_id IN ({placeholders})", handle_ids)
    return [r[0] for r in cur.fetchall()]
```

For 1:1 chats prefer `chat_handle_join` rows where the chat has exactly one non-me member. For group chats, all chats with the contact are valid.

### Step 4: Extract message text properly

Modern iMessages store body in `attributedBody` (NSKeyedArchiver blob), not `text`. Use this extractor — it returns the longest plausible UTF-8 string after each `NSString` marker:

```python
def extract_text(blob):
    """Extract message text from message.attributedBody. Returns None if not parseable."""
    if blob is None: return None
    # Find the longest plausible UTF-8 string with length prefix in the blob.
    best = None
    i = 0
    while i < len(blob):
        b = blob[i]
        length = None; ds = None
        if 0x20 <= b < 0x81:
            length = b; ds = i + 1
        elif b == 0x81 and i + 1 < len(blob):
            length = blob[i+1]; ds = i + 2
        elif b == 0x82 and i + 2 < len(blob):
            length = int.from_bytes(blob[i+1:i+3], "big"); ds = i + 3
        elif b == 0x83 and i + 4 < len(blob):
            length = int.from_bytes(blob[i+1:i+5], "big"); ds = i + 5
        if length and 1 < length < 100000 and ds + length <= len(blob):
            try:
                s = blob[ds:ds+length].decode("utf-8")
                printable = sum(1 for c in s if c.isprintable() or c in "\n\r\t")
                if printable / max(1, len(s)) > 0.95:
                    if best is None or len(s) > len(best):
                        best = s
            except UnicodeDecodeError:
                pass
        i += 1
    return best
```

Long messages may be split across multiple chunks in `attributedBody`. The extractor above returns the longest single chunk — usually the message body. If you need every chunk concatenated, collect all candidates and join them in offset order, but be aware some chunks are formatting metadata, not message text. **For most messages, the longest candidate IS the full message.**

### Step 5: Apple date arithmetic

`message.date` is **nanoseconds since 2001-01-01 UTC**. Convert in Python:

```python
import datetime

def to_apple_ns(dt: datetime.datetime) -> int:
    return int((dt - datetime.datetime(2001, 1, 1)).total_seconds() * 1_000_000_000)

# In SQL, convert back:
#   datetime(m.date/1000000000 + 978307200, 'unixepoch', 'localtime')
```

### Step 6: Search

Pull messages from the target chats, extract bodies, filter in Python (regex / substring match — case insensitive by default), return ranked results:

```python
def search_chats(chat_db, chat_ids, date_range=None, keywords=None):
    """Yield (timestamp, is_from_me, sender_handle, chat_id, body) for matching messages."""
    con = sqlite3.connect(f"file:{chat_db}?mode=ro", uri=True)
    cur = con.cursor()
    placeholders = ",".join("?" * len(chat_ids))
    params = list(chat_ids)
    sql = f"""
        SELECT m.ROWID,
               datetime(m.date/1000000000 + 978307200, 'unixepoch', 'localtime') AS ts,
               m.is_from_me, h.id AS sender, cmj.chat_id, m.text, m.attributedBody
        FROM message m
        JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
        LEFT JOIN handle h ON h.ROWID = m.handle_id
        WHERE cmj.chat_id IN ({placeholders})
    """
    if date_range:
        sql += " AND m.date BETWEEN ? AND ?"
        params += [to_apple_ns(date_range[0]), to_apple_ns(date_range[1])]
    sql += " ORDER BY m.date"
    cur.execute(sql, params)
    for rowid, ts, fromme, sender, chat_id, text, ab in cur:
        body = text if text else extract_text(ab)
        if not body: continue
        if keywords and not any(k.lower() in body.lower() for k in keywords): continue
        yield (ts, bool(fromme), sender, chat_id, body)
```

### Step 7: Chunk if the result set is large

If unfiltered messages > ~2000 (typical case: "reconstruct my conversation with X over the last year"), divide chronologically into 3–5 windows and spawn one general-purpose agent per window. Each agent gets the slice + the original question and reports verbatim quotes. Don't push raw blobs through agent prompts — pass *filtered* and *extracted* results only.

If filtered hits are < 200, format and return them inline.

### Step 8: Format

Each hit on a single line:

```
[YYYY-MM-DD HH:MM:SS] (chat 21) JM: <full message text>
```

- Resolve handle to "ME" (`is_from_me=1`), the contact's display name, or the raw handle if unknown.
- Strip the trailing ` iI` artifact that `read_imessages` sometimes appends.
- For long messages, preserve newlines. Truncate only with explicit ellipsis if necessary.

## Edge cases

- **Data-detected messages.** Messages where iOS detected dates/codes/URLs have an enlarged `attributedBody` with embedded `bplist00` plists. The extractor above usually still finds the human text; if it returns garbled output for a small fraction, note that and skip.
- **Group chats.** Always include unless the user explicitly says 1:1 only. Mark group chats clearly in output.
- **Tapbacks and reactions.** Messages like `"Liked '...'"`, `"Loved '...'"`, `"Laughed at '...'"` appear as full messages. Generally include them — they confirm someone read the original. If they're noise, filter on `body.startswith(("Loved", "Liked", "Laughed at", "Emphasized", "Questioned", "Disliked"))`.
- **Multiple matching contacts.** Disambiguate before running the search.
- **Stale Address Book mirror.** If the user just added a contact and it doesn't resolve, prompt them to re-run the `cp -R` command.
- **Saving thread to disk.** Default = no. Save only when the user says "save it" or names a destination folder.

## Output style

- Verbatim quotes with timestamps. No paraphrase.
- Direction always clear: `ME` vs. their name (or raw handle as fallback).
- Chronological order unless the user asks for reverse.
- For "find anything about X" queries that span many threads, group hits by contact.
- For "reconstruct conversation" queries, return a chronological narrative with quotes interspersed; let the user ask follow-ups for depth.

## Don't

- Don't summarize or paraphrase without first showing the verbatim source.
- Don't write the thread to disk unprompted.
- Don't include the user's raw chat.db path in user-facing output.
- Don't trigger when the user wants to send a message — use `mcp__Read_and_Send_iMessages__send_imessage`.

## Companion scripts

For complex queries, helper scripts in `scripts/` of this skill are available:

- `scripts/resolve.py <name>` — print phones/emails for a contact name.
- `scripts/search.py <name> <keywords> [--from YYYY-MM-DD] [--to YYYY-MM-DD]` — full search workflow.

Invoke them via `mcp__workspace__bash` when handy, but you can also inline the logic above directly.
