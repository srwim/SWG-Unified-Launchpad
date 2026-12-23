import socket
import sys
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import population_push as pp  # noqa: E402
from population_push import fetch_status, headline, merge, parse_status, render  # noqa: E402

SWGEMU_XML = """<?xml version="1.0" encoding="ISO-8859-1"?>
<zoneServer>
<name>Basilisk</name>
<status>up</status>
<users>
<connected>12</connected>
<cap>3000</cap>
<max>45</max>
<total>9999</total>
</users>
<uptime>3600</uptime>
</zoneServer>"""


def counts(accounts=None, characters=None, online=None, peak=None):
    return {"accounts": accounts, "characters": characters, "online": online, "peak": peak}


NOW = datetime(2026, 12, 10, 20, 45, tzinfo=timezone.utc)


class ParseStatus(unittest.TestCase):
    def test_swgemu_xml(self):
        self.assertEqual(parse_status(SWGEMU_XML), counts(characters=12, peak=45))

    def test_swgemu_xml_without_newlines(self):
        # <users> text would concatenate to "12300045..."; must not be read as a count.
        self.assertEqual(parse_status(SWGEMU_XML.replace("\n", "")), counts(characters=12, peak=45))

    def test_xml_attribute(self):
        self.assertEqual(parse_status('<zone><users connected="142"/></zone>'), counts(online=142))

    def test_flat_json(self):
        self.assertEqual(parse_status('{"online": 142, "peak": 300}'), counts(online=142, peak=300))

    def test_nested_json_string_counts(self):
        body = '{"stats": {"Omega": {"most_recent": {"population": "88"}, "highest_population": 512}}}'
        self.assertEqual(parse_status(body), counts(online=88, peak=512))

    def test_accounts_and_characters(self):
        self.assertEqual(parse_status('{"online": 440, "accounts": 186, "characters": 440}'),
                         counts(accounts=186, characters=440, online=440))
        self.assertEqual(parse_status('{"accounts": 0, "characters": 0}'), counts(accounts=0, characters=0))
        self.assertEqual(parse_status('{"accounts": true, "characters": -1}'), counts())

    def test_nested_accounts_are_ignored(self):
        self.assertEqual(parse_status('{"online": 9, "totals": {"accounts": 50000}}'), counts(online=9))

    def test_headline_prefers_accounts_and_keeps_zero(self):
        self.assertEqual(headline(counts(accounts=0, characters=0, online=5)), 0)
        self.assertEqual(headline(counts(characters=3, online=5)), 3)
        self.assertIsNone(headline({}))

    def test_garbage_and_negative(self):
        self.assertEqual(parse_status("<html><body>502</body>"), counts())
        self.assertEqual(parse_status('{"online": -5}'), counts())
        self.assertEqual(parse_status('{"online": true}'), counts())
        self.assertEqual(parse_status(""), counts())


class FetchStatus(unittest.TestCase):
    def test_refuses_private_addresses(self):
        for addr in ("127.0.0.1:44455", "https://127.0.0.1/status.json", "https://localhost/s.json"):
            got, err = fetch_status(addr)
            self.assertEqual(got, {})
            self.assertIn("not a public address", err)

    def test_refuses_plain_http(self):
        self.assertIn("https", fetch_status("http://example.org/status.json")[1])

    def test_swgemu_status_port(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve():
            conn, _ = srv.accept()
            conn.sendall(SWGEMU_XML.encode())
            conn.close()

        threading.Thread(target=serve, daemon=True).start()
        with mock.patch.object(pp, "check_public", lambda host: None):
            self.assertEqual(fetch_status(f"127.0.0.1:{port}"), (counts(characters=12, peak=45), None))
        srv.close()

    def test_reports_missing_count(self):
        with mock.patch.object(pp, "_read_url", lambda url: "<html>hi</html>"):
            self.assertIn("no player count", fetch_status("https://example.org/")[1])

    def test_rejects_registration_totals_as_accounts(self):
        for body in ('{"accounts": 50000, "characters": 440}', '{"accounts": 50000, "online": 440}'):
            with mock.patch.object(pp, "_read_url", lambda url: body):
                got, err = fetch_status("https://example.org/")
                self.assertEqual(got, {})
                self.assertIn("higher than characters", err)


class Merge(unittest.TestCase):
    def test_old_engine_name_from_the_published_app(self):
        subs = pp.rename_soe([{"engine": "SOE"}, {"engine": "Core3"}, {}])
        self.assertEqual(subs, [{"engine": "Source"}, {"engine": "Core3"}, {}])

    def test_fills_registry_server_and_adds_new_ones(self):
        rows = [{"name": "Resto", "website": "https://www.swgr.org", "statusUrl": None}]
        subs = [
            {"id": "resto", "name": "Restoration", "website": "https://swgr.org/", "status": "login.swgr.org:44455",
             "state": "approved", "engine": "Source"},
            {"id": "newbie", "name": "Newbie", "website": "https://newbie.gg", "status": "https://newbie.gg/s.json", "state": "approved"},
            {"id": "wip", "name": "WIP", "website": "https://wip.gg", "status": "https://wip.gg/s.json", "state": "pending"},
            {"id": "bad", "name": "Bad", "state": "approved"},
        ]
        rows, pending = merge(rows, subs)
        self.assertEqual(rows[0], {"name": "Resto", "website": "https://www.swgr.org", "engine": "Source",
                                   "statusUrl": "login.swgr.org:44455", "id": "resto"})
        self.assertEqual([r["name"] for r in rows], ["Resto", "Newbie"])
        self.assertEqual(pending, [{"id": "wip", "name": "WIP", "statusUrl": "https://wip.gg/s.json"}])


class Render(unittest.TestCase):
    def test_accounts_rank_first_and_units_never_mix(self):
        def row(name, **kw):
            return {"name": name, "website": None, "statusUrl": "u", **kw}
        rows = [
            row("Characters", characters=5000, peak=6000, engine="Core3"),
            row("Unstated", online=520),
            row("Down", error="timed out"),
            row("Small", accounts=186, characters=440, engine="Core3"),
            row("Big|Server", accounts=1372, engine="Source") | {"website": "https://big.example"},
            {"name": "Zeta", "website": None, "statusUrl": None},
            {"name": "alpha", "website": None, "statusUrl": None},
        ]
        body = render(rows, NOW).splitlines()
        self.assertEqual(body[2], "Server | Type | Accounts | Characters")
        self.assertEqual(body[4], "[BigServer](https://big.example) | Source | 1,372 | –")
        self.assertEqual(body[5], "Small | Core3 | 186 | 440")
        self.assertTrue(body[7].startswith("**Accounts not reported**"))
        self.assertEqual(body[9], "Server | Type | Characters | Peak")
        self.assertEqual(body[11], "Characters | Core3 | 5,000 | 6,000")
        self.assertEqual(body[12], "Unstated | – | 520† | –")
        self.assertTrue(body[14].startswith("† "))
        self.assertIn("No response: Down", body)
        self.assertIn("Not reporting: alpha, Zeta", body)
        self.assertIn("updated 20:45 UTC", body[-1])

    def test_empty_and_single_group(self):
        self.assertIn("No servers reporting yet", render([], NOW))
        md = render([{"name": "A", "website": None, "statusUrl": "u", "characters": 0}], NOW)
        self.assertIn("A | – | 0 | –", md)
        self.assertNotIn("†", md)
        self.assertNotIn("above", md)

    def test_user_text_cannot_inject_markdown(self):
        rows = [{"name": "[Free](https://evil.example)\n# Big", "website": "https://ok.gg/x)(y",
                 "statusUrl": "u", "online": 1, "peak": None, "engine": "[x](https://evil.example)"}]
        line = render(rows, NOW).splitlines()[6]
        self.assertEqual(line, "Free(https://evil.example) Big | – | 1† | –")


if __name__ == "__main__":
    unittest.main()
