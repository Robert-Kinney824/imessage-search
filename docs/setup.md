# Setup guide

Expanded setup steps and troubleshooting for `imessage-search`.

## Prerequisites

- macOS Ventura (13.x) or newer recommended.
- A host that exposes the Claude skill system plus the `mcp__workspace__bash` and `mcp__cowork__request_cowork_directory` tools. This includes:
  - Claude Code (CLI) with Cowork features
  - Cowork desktop app
- Optional: the `Read_and_Send_iMessages` MCP installed and connected. The skill uses it as a fallback for quick reads and for sending messages; the primary search workflow does not depend on it.

## Step 1 — Full Disk Access

iMessage's `chat.db` lives at `~/Library/Messages/chat.db`. macOS gates that path behind Full Disk Access (FDA). The skill runs in a process spawned by your host app (Claude or Cowork). That host app — not Terminal, not Python — is what needs FDA.

1. Open **System Settings → Privacy & Security → Full Disk Access**.
2. Click the `+` button, navigate to the host app (typically `/Applications/Claude.app`), and add it.
3. Toggle it **ON**.
4. Quit and relaunch the host app. macOS only honors FDA grants after a restart.

You can verify the grant worked by running `bash` from inside a Cowork session and trying `ls -la ~/Library/Messages/`. If you see `chat.db`, you're good.

If you see `operation not permitted`, the grant didn't stick — common causes:
- You added the app but didn't toggle it on.
- You didn't quit the app before clicking "Later" on the relaunch prompt.
- You have multiple installs of the host app (e.g. one in `/Applications` and one in `~/Applications`); FDA is per-binary-path.

## Step 2 — Address Book mirror

The live Address Book DB lives at `~/Library/Application Support/AddressBook/`. Cowork's directory-mount system refuses to mount any path under `~/Library/Application Support` (it's considered a protected location), so the skill needs a copy outside that protected tree.

Run:

```bash
cp -R ~/Library/Application\ Support/AddressBook ~/Library/AddressBook
```

(A symlink doesn't work — Cowork resolves symlinks to their canonical path before checking, so the symlinked dir still appears to be under Application Support.)

The mirror is a snapshot. Re-run the `cp -R` whenever you've added or edited contacts and want the skill to see the change. Two automation options:

**Option A — script:** the `setup.sh` in this repo does the copy plus verifies FDA. Run it whenever you want a fresh mirror.

**Option B — launchd agent:** auto-refresh every hour.

Save to `~/Library/LaunchAgents/com.user.addressbook-mirror.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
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

Then:

```bash
launchctl load ~/Library/LaunchAgents/com.user.addressbook-mirror.plist
```

This needs FDA granted to `rsync` itself OR to the parent that loads the agent. The simpler version that avoids FDA on rsync: bake the `cp -R` into a script you run from Terminal (which already has FDA) and have launchd invoke that script.

## Step 3 — Install the skill

Copy the `imessage-search/` directory (containing `SKILL.md` and `scripts/`) to your Claude skills directory.

- **Claude Code:** `~/.claude/skills/imessage-search/`
- **Cowork:** check `mcp__skills__list_skills` to see where existing skills live and place yours alongside them.

After install, restart the host app or open a new session. Verify the skill is recognized by asking Claude something like "what iMessage search skills do I have?" and confirming `imessage-search` appears.

## Step 4 — First-run smoke test

In a new session, ask:

> "Search my iMessages for the word 'hello' with anyone from this week."

The skill should:

1. Request mounts for `~/Library/Messages` and `~/Library/AddressBook` (you approve once).
2. Run the search.
3. Return verbatim quoted hits.

If you get back "operation not permitted" or "DB not found" errors, return to Steps 1–2.

## Troubleshooting

### "Folder is in a protected host location"

You tried to mount something under `~/Library/Application Support`. Use the mirror at `~/Library/AddressBook` instead.

### "operation not permitted" reading chat.db

FDA isn't granted, or wasn't granted to the right binary. Confirm the path of your host app in System Settings → Privacy & Security → Full Disk Access matches the app you're actually running.

### Contact lookup returns nothing

The mirror is stale. Re-run `cp -R` or `setup.sh`.

### Multiple contacts matched

Refine the query — add a last name, a nickname, or the company name. The skill will list all matches and ask you to pick.

### Messages with binary garble in output

This is an edge case of the `attributedBody` extractor when iOS detected entities (dates, codes, URLs, calendar events) inside the message. The skill still gets the human text right most of the time; if a specific message returns garbled output, it's safe to skip it. PRs to improve the extractor for these cases are welcome.

### sqlite3 not installed in the sandbox

The bash sandbox may lack the `sqlite3` CLI. The skill uses Python's built-in `sqlite3` module instead, which is always present. If a helper script complains about a missing `sqlite3` binary, switch to the Python path.
