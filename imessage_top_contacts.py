#!/usr/bin/env python3
"""Report top iMessage contacts per year from macOS Messages chat.db."""

from __future__ import annotations

import argparse
import csv
import html
import sqlite3
import subprocess
import sys
import webbrowser
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
NS_THRESHOLD = 10_000_000_000
DEFAULT_HTML_REPORT = "imessage_top_contacts_report.html"


@dataclass(frozen=True)
class Row:
    message_id: int
    date_value: int
    contact_label: str


@dataclass
class YearlyResults:
    start_year: int
    end_year: int
    top_n: int
    counts: dict[int, Counter[str]]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Show top contacts from Messages chat.db for each year in a range "
            "(defaults to 2016-2026)."
        )
    )
    parser.add_argument(
        "--db",
        default=str(Path.home() / "Library" / "Messages" / "chat.db"),
        help="Path to Messages chat.db (default: %(default)s)",
    )
    parser.add_argument("--start-year", type=int, default=2016)
    parser.add_argument("--end-year", type=int, default=2026)
    parser.add_argument("--top", type=int, default=10, help="Contacts per year")
    parser.add_argument(
        "--service",
        default="iMessage",
        help="Filter service name (iMessage, SMS, RCS, or all)",
    )
    parser.add_argument(
        "--direction",
        choices=["sent", "received", "both"],
        default="sent",
        help="Count sent, received, or both directions",
    )
    parser.add_argument(
        "--include-group-chats",
        action="store_true",
        help="Include group chats (default is only 1:1 chats)",
    )
    parser.add_argument(
        "--contacts-db",
        action="append",
        help=(
            "Optional path to AddressBook-v*.abcddb for name matching. "
            "Can be supplied multiple times. Defaults to auto-discovery."
        ),
    )
    parser.add_argument(
        "--no-contact-names",
        action="store_true",
        help="Skip mapping handles to contact names",
    )
    parser.add_argument(
        "--csv",
        help="Optional output CSV path (columns: year,rank,contact,message_count)",
    )
    parser.add_argument(
        "--html",
        default=DEFAULT_HTML_REPORT,
        help="HTML report output path (default: %(default)s)",
    )
    parser.add_argument(
        "--no-html",
        action="store_true",
        help="Skip HTML report generation",
    )
    parser.add_argument(
        "--open-html",
        action="store_true",
        help="Open generated HTML report in your default browser",
    )
    parser.add_argument(
        "--open-chrome",
        action="store_true",
        help="Open generated HTML report in Google Chrome (macOS)",
    )
    return parser.parse_args()


def open_db_readonly(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{quote(str(db_path), safe='/')}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def get_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {row[0] for row in rows if row and row[0]}


def get_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row[1] for row in rows}


def build_query(
    message_columns: set[str],
    handle_columns: set[str],
    chat_columns: set[str],
    include_group_chats: bool,
    service: str,
    direction: str,
    start_year: int,
    end_year: int,
) -> tuple[str, list[object]]:
    where_clauses: list[str] = ["m.date IS NOT NULL", "m.date > 0"]
    params: list[object] = []

    start_dt = datetime(start_year, 1, 1, tzinfo=timezone.utc)
    end_dt = datetime(end_year + 1, 1, 1, tzinfo=timezone.utc)
    start_seconds = int((start_dt - APPLE_EPOCH).total_seconds())
    end_seconds = int((end_dt - APPLE_EPOCH).total_seconds())
    start_nanos = start_seconds * 1_000_000_000
    end_nanos = end_seconds * 1_000_000_000

    where_clauses.append(
        "((m.date >= ? AND m.date < ?) OR (m.date >= ? AND m.date < ?))"
    )
    params.extend([start_seconds, end_seconds, start_nanos, end_nanos])

    if direction == "sent":
        where_clauses.append("m.is_from_me = 1")
    elif direction == "received":
        where_clauses.append("m.is_from_me = 0")

    if service.lower() != "all" and "service" in message_columns:
        where_clauses.append("COALESCE(m.service, '') = ?")
        params.append(service)

    if "associated_message_guid" in message_columns:
        where_clauses.append("m.associated_message_guid IS NULL")

    if "associated_message_type" in message_columns:
        where_clauses.append("COALESCE(m.associated_message_type, 0) = 0")

    if "is_deleted" in message_columns:
        where_clauses.append("COALESCE(m.is_deleted, 0) = 0")

    if not include_group_chats:
        where_clauses.append("cl.participant_count = 1")

    where_sql = "\n      AND ".join(where_clauses)

    if "id" in handle_columns and "uncanonicalized_id" in handle_columns:
        contact_expr = "COALESCE(h.id, h.uncanonicalized_id, 'Unknown')"
    elif "id" in handle_columns:
        contact_expr = "COALESCE(h.id, 'Unknown')"
    elif "uncanonicalized_id" in handle_columns:
        contact_expr = "COALESCE(h.uncanonicalized_id, 'Unknown')"
    else:
        contact_expr = "'Unknown'"

    if "display_name" in chat_columns:
        chat_name_expr = "COALESCE(c.display_name, '')"
    else:
        chat_name_expr = "''"

    query = f"""
WITH chat_members AS (
    SELECT
        chj.chat_id AS chat_id,
        COUNT(DISTINCT chj.handle_id) AS participant_count,
        GROUP_CONCAT(DISTINCT {contact_expr}) AS participants
    FROM chat_handle_join AS chj
    LEFT JOIN handle AS h ON h.ROWID = chj.handle_id
    GROUP BY chj.chat_id
),
chat_labels AS (
    SELECT
        c.ROWID AS chat_id,
        cm.participant_count AS participant_count,
        CASE
            WHEN cm.participant_count = 1 THEN cm.participants
            WHEN {chat_name_expr} <> '' THEN '[Group] ' || {chat_name_expr}
            ELSE '[Group] ' || cm.participants
        END AS contact_label
    FROM chat AS c
    JOIN chat_members AS cm ON cm.chat_id = c.ROWID
)
SELECT
    m.ROWID AS message_id,
    m.date AS date_value,
    cl.contact_label AS contact_label
FROM message AS m
JOIN chat_message_join AS cmj ON cmj.message_id = m.ROWID
JOIN chat_labels AS cl ON cl.chat_id = cmj.chat_id
WHERE {where_sql}
"""

    return query, params


def apple_to_local_datetime(value: int) -> datetime:
    if value > NS_THRESHOLD:
        seconds, nanoseconds = divmod(value, 1_000_000_000)
        dt_utc = APPLE_EPOCH + timedelta(seconds=seconds, microseconds=nanoseconds // 1000)
    else:
        dt_utc = APPLE_EPOCH + timedelta(seconds=value)
    return dt_utc.astimezone()


def fetch_rows(
    conn: sqlite3.Connection,
    service: str,
    direction: str,
    include_group_chats: bool,
    start_year: int,
    end_year: int,
):
    message_columns = get_columns(conn, "message")
    handle_columns = get_columns(conn, "handle")
    chat_columns = get_columns(conn, "chat")
    query, params = build_query(
        message_columns=message_columns,
        handle_columns=handle_columns,
        chat_columns=chat_columns,
        include_group_chats=include_group_chats,
        service=service,
        direction=direction,
        start_year=start_year,
        end_year=end_year,
    )

    for message_id, date_value, contact_label in conn.execute(query, params):
        if message_id is None or date_value is None or contact_label is None:
            continue
        try:
            message_int = int(message_id)
            date_int = int(date_value)
        except (TypeError, ValueError):
            continue

        label = str(contact_label).strip()
        if not label:
            continue

        yield Row(message_id=message_int, date_value=date_int, contact_label=label)


def collapse_whitespace(value: str) -> str:
    return " ".join(value.split())


def score_display_name(name: str) -> int:
    score = 0
    if any(char.isalpha() for char in name):
        score += 10
    if " " in name:
        score += 3
    if len(name) >= 4:
        score += 2
    if any(char.isdigit() for char in name):
        score -= 1
    return score


def add_lookup_name(lookup: dict[str, str], key: str, candidate: str) -> None:
    existing = lookup.get(key)
    if existing is None:
        lookup[key] = candidate
        return

    if score_display_name(candidate) > score_display_name(existing):
        lookup[key] = candidate


def phone_lookup_keys(value: str) -> list[str]:
    digits = "".join(char for char in value if char.isdigit())
    if not digits:
        return []

    keys = [f"phone:{digits}"]
    if len(digits) == 11 and digits.startswith("1"):
        keys.append(f"phone:{digits[1:]}")
    if len(digits) >= 10:
        keys.append(f"phone:last10:{digits[-10:]}")
    return keys


def email_lookup_key(value: str) -> str:
    lowered = value.strip().lower()
    if lowered.startswith("mailto:"):
        lowered = lowered[len("mailto:") :]
    return f"email:{lowered}"


def identifier_lookup_keys(value: str) -> list[str]:
    text = value.strip()
    if not text:
        return []

    if "@" in text:
        return [email_lookup_key(text)]

    return phone_lookup_keys(text)


def resolve_identifier(value: str, lookup: dict[str, str]) -> str:
    for key in identifier_lookup_keys(value):
        matched_name = lookup.get(key)
        if matched_name:
            return matched_name
    return value


def resolve_contact_label(label: str, lookup: dict[str, str]) -> str:
    if not label.startswith("[Group] "):
        return resolve_identifier(label, lookup)

    group_suffix = label[len("[Group] ") :]
    if not group_suffix or "," not in group_suffix:
        return label

    participants = [part.strip() for part in group_suffix.split(",") if part.strip()]
    if not participants:
        return label

    resolved = [resolve_identifier(participant, lookup) for participant in participants]
    return "[Group] " + ", ".join(resolved)


def discover_contact_db_paths(explicit_paths: list[str] | None) -> list[Path]:
    if explicit_paths:
        return [Path(path).expanduser() for path in explicit_paths]

    discovered = list(
        Path.home().glob("Library/Application Support/AddressBook/Sources/*/AddressBook-v*.abcddb")
    )
    discovered.extend(
        Path.home().glob("Library/Application Support/AddressBook/AddressBook-v*.abcddb")
    )

    unique_paths: list[Path] = []
    seen: set[Path] = set()
    for path in sorted(discovered):
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique_paths.append(path)

    return unique_paths


def build_record_name_expr(record_columns: set[str]) -> str:
    candidates: list[str] = []

    first = "COALESCE(r.ZFIRSTNAME, '')" if "ZFIRSTNAME" in record_columns else "''"
    last = "COALESCE(r.ZLASTNAME, '')" if "ZLASTNAME" in record_columns else "''"
    candidates.append(f"NULLIF(TRIM({first} || ' ' || {last}), '')")

    for column in ("ZNAME", "ZNICKNAME", "ZORGANIZATION"):
        if column in record_columns:
            candidates.append(f"NULLIF(TRIM(COALESCE(r.{column}, '')), '')")

    return "COALESCE(" + ", ".join(candidates) + ", 'Unknown')"


def load_names_from_contacts_db(db_path: Path, lookup: dict[str, str]) -> None:
    with open_db_readonly(db_path) as conn:
        tables = get_tables(conn)
        if "ZABCDRECORD" not in tables:
            return

        record_columns = get_columns(conn, "ZABCDRECORD")
        name_expr = build_record_name_expr(record_columns)

        if "ZABCDPHONENUMBER" in tables:
            phone_columns = get_columns(conn, "ZABCDPHONENUMBER")
            owner_column = "ZOWNER" if "ZOWNER" in phone_columns else "Z22_OWNER" if "Z22_OWNER" in phone_columns else None
            phone_column = "ZFULLNUMBER" if "ZFULLNUMBER" in phone_columns else "ZLOCALNUMBER" if "ZLOCALNUMBER" in phone_columns else None
            if owner_column and phone_column:
                phone_query = f"""
SELECT {name_expr} AS display_name, p.{phone_column} AS value
FROM ZABCDPHONENUMBER AS p
JOIN ZABCDRECORD AS r ON r.Z_PK = p.{owner_column}
WHERE p.{phone_column} IS NOT NULL
  AND TRIM(p.{phone_column}) <> ''
"""
                for display_name, raw_value in conn.execute(phone_query):
                    if raw_value is None:
                        continue
                    cleaned_name = collapse_whitespace(str(display_name or "").strip())
                    if not cleaned_name or cleaned_name == "Unknown":
                        continue
                    for key in phone_lookup_keys(str(raw_value)):
                        add_lookup_name(lookup, key, cleaned_name)

        if "ZABCDEMAILADDRESS" in tables:
            email_columns = get_columns(conn, "ZABCDEMAILADDRESS")
            owner_column = "ZOWNER" if "ZOWNER" in email_columns else "Z22_OWNER" if "Z22_OWNER" in email_columns else None
            email_column = "ZADDRESS" if "ZADDRESS" in email_columns else "ZADDRESSNORMALIZED" if "ZADDRESSNORMALIZED" in email_columns else None
            if owner_column and email_column:
                email_query = f"""
SELECT {name_expr} AS display_name, e.{email_column} AS value
FROM ZABCDEMAILADDRESS AS e
JOIN ZABCDRECORD AS r ON r.Z_PK = e.{owner_column}
WHERE e.{email_column} IS NOT NULL
  AND TRIM(e.{email_column}) <> ''
"""
                for display_name, raw_value in conn.execute(email_query):
                    if raw_value is None:
                        continue
                    cleaned_name = collapse_whitespace(str(display_name or "").strip())
                    if not cleaned_name or cleaned_name == "Unknown":
                        continue
                    add_lookup_name(lookup, email_lookup_key(str(raw_value)), cleaned_name)


def build_contact_name_lookup(
    explicit_paths: list[str] | None,
) -> tuple[dict[str, str], list[Path], list[str]]:
    lookup: dict[str, str] = {}
    loaded_paths: list[Path] = []
    warnings: list[str] = []

    for db_path in discover_contact_db_paths(explicit_paths):
        if not db_path.exists():
            warnings.append(f"Contacts DB not found: {db_path}")
            continue

        try:
            before = len(lookup)
            load_names_from_contacts_db(db_path, lookup)
            if len(lookup) > before:
                loaded_paths.append(db_path)
        except sqlite3.OperationalError as exc:
            warnings.append(f"Could not read contacts DB {db_path}: {exc}")

    return lookup, loaded_paths, warnings


def compute_yearly_top_contacts(
    rows,
    start_year: int,
    end_year: int,
    top_n: int,
    contact_name_lookup: dict[str, str] | None = None,
) -> YearlyResults:
    counts: dict[int, Counter[str]] = defaultdict(Counter)

    for row in rows:
        try:
            local_dt = apple_to_local_datetime(row.date_value)
        except OverflowError:
            continue

        year = local_dt.year
        if year < start_year or year > end_year:
            continue

        label = row.contact_label
        if contact_name_lookup:
            label = resolve_contact_label(label, contact_name_lookup)

        counts[year][label] += 1

    for year in range(start_year, end_year + 1):
        counts.setdefault(year, Counter())

    return YearlyResults(start_year=start_year, end_year=end_year, top_n=top_n, counts=dict(counts))


def print_results(results: YearlyResults) -> None:
    for year in range(results.start_year, results.end_year + 1):
        print(f"\n{year}")
        top_contacts = results.counts[year].most_common(results.top_n)
        if not top_contacts:
            print("  (no messages found)")
            continue

        for rank, (contact, count) in enumerate(top_contacts, start=1):
            print(f"  {rank:>2}. {contact} - {count}")


def write_csv(results: YearlyResults, csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["year", "rank", "contact", "message_count"])

        for year in range(results.start_year, results.end_year + 1):
            for rank, (contact, count) in enumerate(
                results.counts[year].most_common(results.top_n), start=1
            ):
                writer.writerow([year, rank, contact, count])


def build_html_report(
    results: YearlyResults,
    source_description: str,
    names_enabled: bool,
    contact_db_count: int,
) -> str:
    generated_at = datetime.now().strftime("%B %d, %Y %I:%M %p")

    total_messages = 0
    unique_contacts: set[str] = set()
    cards: list[str] = []

    for year in range(results.start_year, results.end_year + 1):
        year_counts = results.counts[year]
        total_messages += sum(year_counts.values())
        unique_contacts.update(year_counts.keys())
        entries = year_counts.most_common(results.top_n)

        if not entries:
            cards.append(
                f"""
<section class=\"year-card\">
  <h2>{year}</h2>
  <p class=\"empty\">No messages found for this year.</p>
</section>
"""
            )
            continue

        max_count = entries[0][1]
        rows: list[str] = []
        for rank, (contact, count) in enumerate(entries, start=1):
            width = 8.0 if max_count == 0 else max(8.0, (count / max_count) * 100)
            rows.append(
                """
<li>
  <div class=\"row-head\">
    <span class=\"rank\">#{rank}</span>
    <span class=\"name\">{name}</span>
    <span class=\"count\">{count}</span>
  </div>
  <div class=\"bar-track\"><span class=\"bar-fill\" style=\"width:{width:.1f}%\"></span></div>
</li>
""".format(
                    rank=rank,
                    name=html.escape(contact),
                    count=count,
                    width=width,
                )
            )

        cards.append(
            f"""
<section class=\"year-card\">
  <h2>{year}</h2>
  <ol>
    {''.join(rows)}
  </ol>
</section>
"""
        )

    names_text = (
        f"Name matching enabled ({contact_db_count} contacts database files loaded)."
        if names_enabled
        else "Name matching disabled."
    )

    return f"""<!doctype html>
<html lang=\"en\">
<head>
  <meta charset=\"utf-8\" />
  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />
  <title>iMessage Top Contacts</title>
  <style>
    :root {{
      --ink: #1f2933;
      --ink-soft: #52606d;
      --card: rgba(255, 255, 255, 0.85);
      --accent: #ff6b6b;
      --accent-2: #2ec4b6;
      --bg-a: #fff4e6;
      --bg-b: #ffe8d6;
      --bg-c: #e3fdf5;
      --shadow: 0 14px 30px rgba(48, 55, 66, 0.14);
    }}

    * {{ box-sizing: border-box; }}

    body {{
      margin: 0;
      min-height: 100vh;
      color: var(--ink);
      font-family: "Avenir Next", "Futura", "Trebuchet MS", sans-serif;
      background:
        radial-gradient(1200px 700px at 10% -20%, #ffd6a5 0%, transparent 65%),
        radial-gradient(900px 600px at 95% 0%, #c7f9cc 0%, transparent 60%),
        linear-gradient(135deg, var(--bg-a), var(--bg-b) 45%, var(--bg-c));
      padding: 28px;
    }}

    .wrap {{
      max-width: 1200px;
      margin: 0 auto;
    }}

    .hero {{
      background: linear-gradient(120deg, rgba(255,255,255,0.82), rgba(255,255,255,0.72));
      border: 1px solid rgba(255, 255, 255, 0.66);
      border-radius: 24px;
      padding: 26px;
      box-shadow: var(--shadow);
      backdrop-filter: blur(4px);
    }}

    h1 {{
      margin: 0 0 10px 0;
      font-size: clamp(1.8rem, 2.6vw, 2.6rem);
      letter-spacing: 0.02em;
    }}

    .meta {{
      margin: 4px 0;
      color: var(--ink-soft);
      font-size: 0.98rem;
    }}

    .stats {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-top: 14px;
    }}

    .pill {{
      background: rgba(255, 255, 255, 0.92);
      border: 1px solid rgba(90, 103, 114, 0.18);
      border-radius: 999px;
      padding: 7px 12px;
      font-size: 0.88rem;
      color: var(--ink-soft);
    }}

    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
      gap: 16px;
      margin-top: 18px;
    }}

    .year-card {{
      background: var(--card);
      border: 1px solid rgba(255, 255, 255, 0.8);
      border-radius: 18px;
      box-shadow: var(--shadow);
      padding: 16px;
      animation: rise 360ms ease both;
    }}

    .year-card h2 {{
      margin: 0 0 10px 0;
      font-size: 1.2rem;
    }}

    .year-card ol {{
      margin: 0;
      padding-left: 0;
      list-style: none;
      display: grid;
      gap: 10px;
    }}

    .row-head {{
      display: flex;
      align-items: baseline;
      gap: 8px;
    }}

    .rank {{
      color: var(--accent);
      font-weight: 700;
      min-width: 2.2rem;
    }}

    .name {{
      flex: 1;
      font-weight: 600;
      overflow-wrap: anywhere;
    }}

    .count {{
      color: var(--ink-soft);
      font-variant-numeric: tabular-nums;
    }}

    .bar-track {{
      width: 100%;
      height: 9px;
      border-radius: 999px;
      background: rgba(80, 96, 112, 0.16);
      margin-top: 6px;
      overflow: hidden;
    }}

    .bar-fill {{
      display: block;
      height: 100%;
      border-radius: 999px;
      background: linear-gradient(90deg, var(--accent), var(--accent-2));
      transition: width 350ms ease;
    }}

    .empty {{
      margin: 0;
      color: var(--ink-soft);
      font-style: italic;
    }}

    @keyframes rise {{
      from {{ opacity: 0; transform: translateY(8px); }}
      to {{ opacity: 1; transform: translateY(0); }}
    }}

    @media (max-width: 640px) {{
      body {{ padding: 16px; }}
      .hero {{ padding: 18px; border-radius: 18px; }}
      .year-card {{ border-radius: 14px; }}
    }}
  </style>
</head>
<body>
  <main class=\"wrap\">
    <section class=\"hero\">
      <h1>iMessage Top Contacts</h1>
      <p class=\"meta\">{html.escape(source_description)}</p>
      <p class=\"meta\">{html.escape(names_text)}</p>
      <p class=\"meta\">Generated {html.escape(generated_at)}</p>
      <div class=\"stats\">
        <span class=\"pill\">Years: {results.start_year}-{results.end_year}</span>
        <span class=\"pill\">Top per year: {results.top_n}</span>
        <span class=\"pill\">Total counted messages: {total_messages}</span>
        <span class=\"pill\">Unique contacts in range: {len(unique_contacts)}</span>
      </div>
    </section>

    <section class=\"grid\">
      {''.join(cards)}
    </section>
  </main>
</body>
</html>
"""


def write_html_report(
    results: YearlyResults,
    html_path: Path,
    source_description: str,
    names_enabled: bool,
    contact_db_count: int,
) -> None:
    html_path.parent.mkdir(parents=True, exist_ok=True)
    content = build_html_report(
        results=results,
        source_description=source_description,
        names_enabled=names_enabled,
        contact_db_count=contact_db_count,
    )
    html_path.write_text(content, encoding="utf-8")


def main() -> int:
    args = parse_args()

    if args.start_year > args.end_year:
        print("Error: --start-year must be <= --end-year", file=sys.stderr)
        return 2

    if args.top < 1:
        print("Error: --top must be >= 1", file=sys.stderr)
        return 2

    db_path = Path(args.db).expanduser()
    if not db_path.exists():
        print(f"Error: database not found at {db_path}", file=sys.stderr)
        return 2

    contact_lookup: dict[str, str] = {}
    contact_db_paths: list[Path] = []
    if not args.no_contact_names:
        contact_lookup, contact_db_paths, warnings = build_contact_name_lookup(args.contacts_db)
        for warning in warnings:
            print(f"Warning: {warning}", file=sys.stderr)

        if not contact_lookup:
            print(
                "Warning: no contact names found. Falling back to phone numbers/emails.",
                file=sys.stderr,
            )

    try:
        with open_db_readonly(db_path) as conn:
            rows = fetch_rows(
                conn,
                service=args.service,
                direction=args.direction,
                include_group_chats=args.include_group_chats,
                start_year=args.start_year,
                end_year=args.end_year,
            )
            results = compute_yearly_top_contacts(
                rows=rows,
                start_year=args.start_year,
                end_year=args.end_year,
                top_n=args.top,
                contact_name_lookup=contact_lookup if contact_lookup else None,
            )
    except sqlite3.OperationalError as exc:
        print("Failed to read Messages database.", file=sys.stderr)
        print(
            "Tip: give your terminal app Full Disk Access in macOS Settings -> Privacy & Security.",
            file=sys.stderr,
        )
        print(f"SQLite error: {exc}", file=sys.stderr)
        return 1

    print_results(results)

    if args.csv:
        csv_path = Path(args.csv).expanduser()
        write_csv(results, csv_path)
        print(f"\nCSV written to: {csv_path}")

    if not args.no_html:
        html_path = Path(args.html).expanduser()
        source_description = (
            f"Source: {db_path} | service={args.service} | direction={args.direction} | "
            f"group_chats={'yes' if args.include_group_chats else 'no'}"
        )
        write_html_report(
            results=results,
            html_path=html_path,
            source_description=source_description,
            names_enabled=not args.no_contact_names,
            contact_db_count=len(contact_db_paths),
        )
        print(f"HTML report written to: {html_path}")

        if args.open_html:
            webbrowser.open(html_path.resolve().as_uri())

        if args.open_chrome:
            subprocess.run(["open", "-a", "Google Chrome", str(html_path.resolve())], check=False)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
