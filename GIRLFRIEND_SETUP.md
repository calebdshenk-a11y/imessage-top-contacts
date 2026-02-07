# How To Run This On Your Mac

This script stays local on your computer and reads your own iMessage + Contacts databases.

## 1) Open Terminal

Use Spotlight (`Cmd + Space`) and type `Terminal`.

## 2) Get the project

If it is on GitHub:

```bash
git clone https://github.com/YOUR-USERNAME/imessage-top-contacts.git
cd imessage-top-contacts
```

If you got a ZIP file:

1. Unzip it
2. In Terminal, `cd` into that folder

## 3) Give Terminal Full Disk Access (one-time)

1. Open **System Settings**
2. Go to **Privacy & Security**
3. Open **Full Disk Access**
4. Turn on access for Terminal (or iTerm)
5. Fully quit and reopen Terminal

## 4) Run the analyzer

```bash
python3 imessage_top_contacts.py --open-chrome
```

What you get:
- Top 10 contacts for each year (2016-2026)
- Contact names (instead of just phone numbers, when matched)
- A cute HTML report opened in Chrome

## 5) Optional commands

```bash
# Save CSV too
python3 imessage_top_contacts.py --csv my_top_contacts.csv --open-chrome

# Different range
python3 imessage_top_contacts.py --start-year 2018 --end-year 2025 --open-chrome
```

## Notes

- Nothing is uploaded anywhere by this script.
- It runs fully local on your Mac.
