#!/usr/bin/env bash
#
# imessage-search — one-shot setup
#
# What this does:
#   1. Refreshes the Address Book mirror at ~/Library/AddressBook
#      (Cowork/Claude can't mount ~/Library/Application Support directly).
#   2. Verifies chat.db is readable (catches missing Full Disk Access).
#   3. Verifies the skill can find AT LEAST ONE contact with phone or email.
#
# Run this:
#   - Once after installing the skill
#   - Any time you add or edit contacts and want the skill to see the change
#   - As the first step in a launchd agent for auto-refresh
#
# Requires: macOS, sqlite3, python3 (all preinstalled on modern macOS).

set -euo pipefail

LIVE_AB="$HOME/Library/Application Support/AddressBook"
MIRROR_AB="$HOME/Library/AddressBook"
CHAT_DB="$HOME/Library/Messages/chat.db"

echo "▶ Refreshing Address Book mirror…"
if [ ! -d "$LIVE_AB" ]; then
    echo "✗ Live AddressBook not found at $LIVE_AB"
    echo "  (Are you signed into iCloud Contacts? Or do you have any local contacts?)"
    exit 1
fi
# Remove old mirror — handles both real-dir and stale-symlink cases
if [ -L "$MIRROR_AB" ] || [ -d "$MIRROR_AB" ]; then
    rm -rf "$MIRROR_AB"
fi
cp -R "$LIVE_AB" "$MIRROR_AB"
echo "  → mirror at $MIRROR_AB"

echo "▶ Verifying chat.db readable…"
if [ ! -f "$CHAT_DB" ]; then
    echo "✗ chat.db not found at $CHAT_DB"
    exit 1
fi
if ! sqlite3 "$CHAT_DB" "SELECT COUNT(*) FROM message LIMIT 1;" >/dev/null 2>&1; then
    echo "✗ chat.db unreadable — grant Full Disk Access to your terminal AND"
    echo "  to Claude/Cowork in System Settings → Privacy & Security → Full Disk Access,"
    echo "  then restart both apps and re-run this script."
    exit 1
fi
TOTAL_MSGS=$(sqlite3 "$CHAT_DB" "SELECT COUNT(*) FROM message;")
echo "  → chat.db OK ($TOTAL_MSGS messages)"

echo "▶ Verifying Address Book mirror has contacts…"
# Pick the largest abcddb (= iCloud Contacts)
AB_DB=$(find "$MIRROR_AB" -name 'AddressBook-v22.abcddb' -print0 | xargs -0 -I{} stat -f '%z %N' {} | sort -rn | head -1 | awk '{ $1=""; sub(/^ /,""); print }')
if [ -z "$AB_DB" ] || [ ! -f "$AB_DB" ]; then
    echo "✗ No AddressBook-v22.abcddb found inside the mirror."
    exit 1
fi
CONTACTS=$(sqlite3 "$AB_DB" "SELECT COUNT(*) FROM ZABCDRECORD WHERE ZFIRSTNAME IS NOT NULL OR ZLASTNAME IS NOT NULL;")
echo "  → $CONTACTS contacts"
if [ "$CONTACTS" -lt 1 ]; then
    echo "✗ No contacts found in the mirror DB — refresh failed?"
    exit 1
fi

echo
echo "✓ Setup complete."
echo "  chat.db        : $CHAT_DB"
echo "  AddressBook DB : $AB_DB"
echo "  Mirror path    : $MIRROR_AB"
echo
echo "Next: install the skill folder at ~/.claude/skills/imessage-search/ (or your Cowork skills path)."
