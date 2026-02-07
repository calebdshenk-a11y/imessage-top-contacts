import sqlite3
import tempfile
import unittest
from pathlib import Path

from imessage_top_contacts import (
    build_contact_name_lookup,
    compute_yearly_top_contacts,
    fetch_rows,
    resolve_contact_label,
    write_html_report,
)


def to_apple_seconds(year: int, month: int, day: int) -> int:
    # 2001-01-01 to date in UTC, in whole seconds.
    import datetime as dt

    apple_epoch = dt.datetime(2001, 1, 1, tzinfo=dt.timezone.utc)
    target = dt.datetime(year, month, day, tzinfo=dt.timezone.utc)
    return int((target - apple_epoch).total_seconds())


class IMessageTopContactsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.chat_db_path = Path(self.temp_dir.name) / "chat.db"
        self.contacts_db_path = Path(self.temp_dir.name) / "AddressBook-v22.abcddb"

        self.chat_conn = sqlite3.connect(self.chat_db_path)
        self.contacts_conn = sqlite3.connect(self.contacts_db_path)

        self.chat_conn.executescript(
            """
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY,
                date INTEGER,
                is_from_me INTEGER,
                service TEXT,
                associated_message_guid TEXT,
                associated_message_type INTEGER,
                is_deleted INTEGER
            );

            CREATE TABLE chat (
                ROWID INTEGER PRIMARY KEY,
                display_name TEXT
            );

            CREATE TABLE handle (
                ROWID INTEGER PRIMARY KEY,
                id TEXT,
                uncanonicalized_id TEXT
            );

            CREATE TABLE chat_message_join (
                chat_id INTEGER,
                message_id INTEGER
            );

            CREATE TABLE chat_handle_join (
                chat_id INTEGER,
                handle_id INTEGER
            );
            """
        )

        self.contacts_conn.executescript(
            """
            CREATE TABLE ZABCDRECORD (
                Z_PK INTEGER PRIMARY KEY,
                ZFIRSTNAME TEXT,
                ZLASTNAME TEXT,
                ZNICKNAME TEXT,
                ZORGANIZATION TEXT,
                ZNAME TEXT
            );

            CREATE TABLE ZABCDPHONENUMBER (
                Z_PK INTEGER PRIMARY KEY,
                ZOWNER INTEGER,
                ZFULLNUMBER TEXT
            );

            CREATE TABLE ZABCDEMAILADDRESS (
                Z_PK INTEGER PRIMARY KEY,
                ZOWNER INTEGER,
                ZADDRESS TEXT
            );
            """
        )

        # Contacts in Messages DB
        self.chat_conn.execute("INSERT INTO handle (ROWID, id) VALUES (1, '+15555550111')")
        self.chat_conn.execute("INSERT INTO handle (ROWID, id) VALUES (2, '+15555550222')")

        # One-to-one chats
        self.chat_conn.execute("INSERT INTO chat (ROWID, display_name) VALUES (1, NULL)")
        self.chat_conn.execute("INSERT INTO chat (ROWID, display_name) VALUES (2, NULL)")
        self.chat_conn.execute("INSERT INTO chat_handle_join (chat_id, handle_id) VALUES (1, 1)")
        self.chat_conn.execute("INSERT INTO chat_handle_join (chat_id, handle_id) VALUES (2, 2)")

        # 2019: 2 sent to contact1, 1 sent to contact2
        messages = [
            (1, to_apple_seconds(2019, 1, 5), 1, "iMessage"),
            (2, to_apple_seconds(2019, 2, 6), 1, "iMessage"),
            (3, to_apple_seconds(2019, 3, 7), 1, "iMessage"),
            # 2020: one in nanoseconds to contact2
            (4, to_apple_seconds(2020, 4, 8) * 1_000_000_000, 1, "iMessage"),
            # Received; should be excluded for sent mode
            (5, to_apple_seconds(2019, 4, 9), 0, "iMessage"),
        ]
        self.chat_conn.executemany(
            "INSERT INTO message (ROWID, date, is_from_me, service, associated_message_guid, associated_message_type, is_deleted) VALUES (?, ?, ?, ?, NULL, 0, 0)",
            messages,
        )

        # Link messages to chats
        self.chat_conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, 1)")
        self.chat_conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, 2)")
        self.chat_conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (2, 3)")
        self.chat_conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (2, 4)")
        self.chat_conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (2, 5)")

        # Contacts DB mappings
        self.contacts_conn.execute(
            "INSERT INTO ZABCDRECORD (Z_PK, ZFIRSTNAME, ZLASTNAME, ZNAME) VALUES (1, 'Taylor', 'Swift', 'Taylor Swift')"
        )
        self.contacts_conn.execute(
            "INSERT INTO ZABCDRECORD (Z_PK, ZFIRSTNAME, ZLASTNAME, ZNAME) VALUES (2, 'Blake', 'Lively', 'Blake Lively')"
        )
        self.contacts_conn.execute(
            "INSERT INTO ZABCDRECORD (Z_PK, ZFIRSTNAME, ZLASTNAME, ZNAME) VALUES (3, 'Mail', 'Friend', 'Mail Friend')"
        )

        self.contacts_conn.execute(
            "INSERT INTO ZABCDPHONENUMBER (Z_PK, ZOWNER, ZFULLNUMBER) VALUES (1, 1, '+1 (555) 555-0111')"
        )
        self.contacts_conn.execute(
            "INSERT INTO ZABCDPHONENUMBER (Z_PK, ZOWNER, ZFULLNUMBER) VALUES (2, 2, '+15555550222')"
        )
        self.contacts_conn.execute(
            "INSERT INTO ZABCDEMAILADDRESS (Z_PK, ZOWNER, ZADDRESS) VALUES (1, 3, 'friend@example.com')"
        )

        self.chat_conn.commit()
        self.contacts_conn.commit()

    def tearDown(self) -> None:
        self.chat_conn.close()
        self.contacts_conn.close()
        self.temp_dir.cleanup()

    def test_yearly_results_with_name_mapping(self) -> None:
        rows = fetch_rows(
            self.chat_conn,
            service="iMessage",
            direction="sent",
            include_group_chats=False,
            start_year=2019,
            end_year=2020,
        )
        raw_results = compute_yearly_top_contacts(rows, start_year=2019, end_year=2020, top_n=10)

        top_2019_raw = raw_results.counts[2019].most_common(2)
        self.assertEqual(top_2019_raw[0][0], "+15555550111")
        self.assertEqual(top_2019_raw[0][1], 2)
        self.assertEqual(top_2019_raw[1][0], "+15555550222")
        self.assertEqual(top_2019_raw[1][1], 1)

        lookup, loaded_paths, warnings = build_contact_name_lookup([str(self.contacts_db_path)])
        self.assertTrue(lookup)
        self.assertFalse(warnings)
        self.assertEqual(len(loaded_paths), 1)

        self.assertEqual(resolve_contact_label("+15555550111", lookup), "Taylor Swift")
        self.assertEqual(resolve_contact_label("friend@example.com", lookup), "Mail Friend")

        rows = fetch_rows(
            self.chat_conn,
            service="iMessage",
            direction="sent",
            include_group_chats=False,
            start_year=2019,
            end_year=2020,
        )
        named_results = compute_yearly_top_contacts(
            rows,
            start_year=2019,
            end_year=2020,
            top_n=10,
            contact_name_lookup=lookup,
        )

        top_2019_named = named_results.counts[2019].most_common(2)
        self.assertEqual(top_2019_named[0][0], "Taylor Swift")
        self.assertEqual(top_2019_named[0][1], 2)
        self.assertEqual(top_2019_named[1][0], "Blake Lively")
        self.assertEqual(top_2019_named[1][1], 1)

        top_2020_named = named_results.counts[2020].most_common(1)
        self.assertEqual(top_2020_named[0][0], "Blake Lively")
        self.assertEqual(top_2020_named[0][1], 1)

    def test_html_report_written(self) -> None:
        rows = fetch_rows(
            self.chat_conn,
            service="iMessage",
            direction="sent",
            include_group_chats=False,
            start_year=2019,
            end_year=2020,
        )
        results = compute_yearly_top_contacts(rows, start_year=2019, end_year=2020, top_n=10)

        output = Path(self.temp_dir.name) / "report.html"
        write_html_report(
            results=results,
            html_path=output,
            source_description="unit test",
            names_enabled=False,
            contact_db_count=0,
        )

        self.assertTrue(output.exists())
        text = output.read_text(encoding="utf-8")
        self.assertIn("iMessage Top Contacts", text)
        self.assertIn("2019", text)


if __name__ == "__main__":
    unittest.main()
