# iMessage Top Contacts (Names + Cute HTML)

This project reads your macOS Messages database and returns your top contacts per year.

Default behavior:
- Uses `~/Library/Messages/chat.db`
- Counts **sent** messages (`--direction sent`)
- Filters to `--service iMessage`
- Uses only 1:1 chats (group chats excluded)
- Looks up names from your Contacts database
- Prints top 10 contacts per year from 2016 to 2026
- Generates a styled HTML report: `imessage_top_contacts_report.html`

## Quick run (your Mac)

```bash
cd "/Users/calebshenk/Desktop/Files/Codex projects/imessage update"
python3 imessage_top_contacts.py --open-chrome
```

If Chrome is installed, this opens the HTML report automatically.

## Output options

```bash
# Also save CSV
python3 imessage_top_contacts.py --csv top_contacts_2016_2026.csv

# Change year range
python3 imessage_top_contacts.py --start-year 2018 --end-year 2025

# Count both sent + received
python3 imessage_top_contacts.py --direction both

# Include group chats
python3 imessage_top_contacts.py --include-group-chats

# Include SMS too (or use --service all)
python3 imessage_top_contacts.py --service SMS

# Skip name matching (show raw phone numbers/emails)
python3 imessage_top_contacts.py --no-contact-names

# Write HTML to a custom path
python3 imessage_top_contacts.py --html results/report.html

# Skip HTML creation
python3 imessage_top_contacts.py --no-html
```

## If you get permission errors

macOS protects both Messages and Contacts databases.

Enable Full Disk Access for your terminal app:

1. Open **System Settings**
2. Go to **Privacy & Security**
3. Open **Full Disk Access**
4. Enable your terminal app (`Terminal`, `iTerm`, or Codex app host)
5. Re-run the script

## Share on GitHub

```bash
cd "/Users/calebshenk/Desktop/Files/Codex projects/imessage update"
git init
git add .
git commit -m "Add iMessage yearly top contacts analyzer"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/imessage-top-contacts.git
git push -u origin main
```

## Send-to-GF instructions

A ready-to-send version is in:

- `GIRLFRIEND_SETUP.md`

She can run the same script on her own Mac and it will analyze her own Messages + Contacts data locally.
