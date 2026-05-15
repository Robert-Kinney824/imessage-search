# imessage-search

A Claude skill that lets Claude search a macOS user's iMessage history with full-text precision — resolve a contact by name, pull the thread, search the message bodies, return verbatim quotes with timestamps and clear sender attribution. For long threads it chunks across parallel agents.

Works inside Claude Code, Cowork, or any host that supports skills + the `mcp__workspace__bash` and `mcp__cowork__request_cowork_directory` tools.

## Why this exists

The iMessage MCP servers in the wild are good at sending and reading the last N messages, but they don't do search well — and modern iMessages store body text as a binary `NSKeyedArchiver` blob (`attributedBody`), not plain text. This skill encodes the workflow that actually works: mount `~/Library/Messages/chat.db`, query with SQL, extract message text from `attributedBody`, resolve contacts via `~/Library/Application Support/AddressBook/`, chunk long results across parallel sub-agents.

## What it does

- Resolves contact name → phones + emails via the iCloud Contacts DB.
- Normalizes phone formats (AddressBook stores `+1 (512) 657-2987`, chat.db stores `+15126572987`).
- Joins through `handle` and `chat_handle_join` to find every chat (1:1 and group) the contact is in.
- Pulls messages, extracts text from `attributedBody`, filters by keyword and/or date range.
- Returns verbatim quoted hits with timestamps and clear `ME` vs. contact attribution.
- Spawns parallel sub-agents for large result sets.

## Install

### macOS prerequisites (one-time)

1. **Full Disk Access.** System Settings → Privacy & Security → Full Disk Access → add and enable the parent app (Claude / Cowork). This is what unlocks `~/Library/Messages/chat.db`.

2. **Address Book mirror.** Cowork's mount system refuses to mount any path under `~/Library/Application Support` (a protected location), but the live AddressBook database lives there. Workaround — copy it to a mountable location:

   ```bash
   cp -R ~/Library/Application\ Support/AddressBook ~/Library/AddressBook
   ```

   Re-run this whenever you've added or edited contacts and want the skill to see the change. If you want it always fresh, see "Auto-refresh" below.

### Install the skill

Drop the `imessage-search/` folder (containing `SKILL.md` and the `scripts/` directory) into your Claude skills directory. Typical locations:

- `~/.claude/skills/imessage-search/`  (Claude Code)
- For Cowork: install as a plugin or place in your Cowork skills folder (location varies by Cowork version — check `mcp__skills__list_skills` for the expected path).

### Auto-refresh the Address Book mirror (optional)

A `launchd` agent that rsyncs every hour:

```xml
<!-- ~/Library/LaunchAgents/com.user.addressbook-mirror.plist -->
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.user.addressbook-mirror</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/rsync</string>
        <string>-a</string>
        <string>--delete</string>
        <string>/Users/YOURUSER/Library/Application Support/AddressBook/</string>
        <string>/Users/YOURUSER/Library/AddressBook/</string>
    </array>
    <key>StartInterval</key>
    <integer>3600</integer>
    <key>RunAtLoad</key>
    <true/>
</dict>
</plist>
```

Then: `launchctl load ~/Library/LaunchAgents/com.user.addressbook-mirror.plist`

## Usage

You don't invoke the skill explicitly — it triggers on natural-language queries about searching your texts:

- "Search my texts with Bill about the retainer in May 2025."
- "What did I say to John Michael about recording?"
- "Find anything in my texts that mentions Latham."
- "When did I last talk to Adam?"
- "Reconstruct my conversation with Austin Elam over the last month."

The skill:
1. Auto-requests mounts for `~/Library/Messages` and `~/Library/AddressBook` (you approve once per session).
2. Resolves the contact via Address Book.
3. Runs the search.
4. Returns dated, attributed quotes inline (or chunks across agents if the result set is large).

For sending messages or reading the latest few, use the iMessage MCP tools directly — `send_imessage` and `read_imessages`. This skill is purpose-built for search.

## What's in the box

- `SKILL.md` — the skill description and instructions Claude reads at invocation time.
- `scripts/extract.py` — the `attributedBody` text extractor.
- `scripts/resolve.py` — contact name → phones/emails CLI.
- `scripts/search.py` — full search CLI you can also run by hand.
- `docs/setup.md` — expanded setup guide with troubleshooting.

## Compatibility

- macOS only.
- Tested against `chat.db` schema as of macOS Sequoia (15.x) and Sonoma (14.x).
- Tested against `AddressBook-v22.abcddb` schema for iCloud, On My Mac, and Google sources.
- Earlier macOS versions probably work but `attributedBody` extraction was less common before macOS Ventura (13.x) — older messages may have plain `text` populated, in which case the skill falls through to the simpler path.

## Privacy

This skill reads, in-process, copies of your `chat.db` and `AddressBook-v22.abcddb`. It does not transmit them anywhere; analyses happen in your local Cowork/Claude sandbox. It writes nothing to disk unless you ask. If you want extra-belt-and-suspenders posture, install Cowork with restricted egress.

## License

MIT — see [LICENSE](LICENSE).

## Contributing

PRs welcome. Two especially-wanted improvements:

- A robust `attributedBody` parser that handles the edge case of messages with detected entities (dates, codes, URLs) without spilling embedded bplist binary into the output. The current extractor handles ~95% of real-world messages.
- Support for non-macOS hosts that have synced iMessage data via other means (e.g. iCloud Drive backups), so the skill could work on iOS- or Linux-hosted setups.
