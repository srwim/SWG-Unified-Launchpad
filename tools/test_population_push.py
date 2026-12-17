import socket
import sys
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import population_push as pp  # noqa: E402
from population_push import fetch_status, merge, parse_status, render  # noqa: E402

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
NOW = datetime(2026, 12, 10, 20, 45, tzinfo=timezone.utc)


class ParseStatus(unittest.TestCase):
    def test_swgemu_xml(self):
        self.assertEqual(parse_status(SWGEMU_XML), (12, 45))

    def test_swgemu_xml_without_newlines(self):
        # <users> text would concatenate to "12300045..."; must not be read as a count.
        self.assertEqual(parse_status(SWGEMU_XML.replace("\n", "")), (12, 45))

    def test_xml_attribute(self):
        self.assertEqual(parse_status('<zone><users connected="142"/></zone>'), (142, None))

    def test_flat_json(self):
        self.assertEqual(parse_status('{"online": 142, "peak": 300}'), (142, 300))

    def test_nested_json_string_counts(self):
        body = '{"stats": {"Omega": {"most_recent": {"population": "88"}, "highest_population": 512}}}'
        self.assertEqual(parse_status(body), (88, 512))

    def test_garbage_and_negative(self):
        self.assertEqual(parse_status("<html><body>502</body>"), (None, None))
        self.assertEqual(parse_status('{"online": -5}'), (None, None))
        self.assertEqual(parse_status('{"online": true}'), (None, None))
        self.assertEqual(parse_status(""), (None, None))


class FetchStatus(unittest.TestCase):
    def test_refuses_private_addresses(self):
        for addr in ("127.0.0.1:44455", "https://127.0.0.1/status.json", "https://localhost/s.json"):
            online, _, err = fetch_status(addr)
            self.assertIsNone(online)
            self.assertIn("not a public address", err)

    def test_refuses_plain_http(self):
        self.assertIn("https", fetch_status("http://example.org/status.json")[2])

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
            self.assertEqual(fetch_status(f"127.0.0.1:{port}"), (12, 45, None))
        srv.close()

    def test_reports_missing_count(self):
        with mock.patch.object(pp, "_read_url", lambda url: "<html>hi</html>"):
            self.assertIn("no player count", fetch_status("https://example.org/")[2])


class Merge(unittest.TestCase):
    def test_fills_registry_server_and_adds_new_ones(self):
        rows = [{"name": "Resto", "website": "https://www.swgr.org", "statusUrl": None}]
        subs = [
            {"id": "resto", "name": "Restoration", "website": "https://swgr.org/", "status": "login.swgr.org:44455",
             "state": "approved", "engine": "SOE"},
            {"id": "newbie", "name": "Newbie", "website": "https://newbie.gg", "status": "https://newbie.gg/s.json", "state": "approved"},
            {"id": "wip", "name": "WIP", "website": "https://wip.gg", "status": "https://wip.gg/s.json", "state": "pending"},
            {"id": "bad", "name": "Bad", "state": "approved"},
        ]
        rows, pending = merge(rows, subs)
        self.assertEqual(rows[0], {"name": "Resto", "website": "https://www.swgr.org", "engine": "SOE",
                                   "statusUrl": "login.swgr.org:44455", "id": "resto"})
        self.assertEqual([r["name"] for r in rows], ["Resto", "Newbie"])
        self.assertEqual(pending, [{"id": "wip", "name": "WIP", "statusUrl": "https://wip.gg/s.json"}])


class Render(unittest.TestCase):
    def test_sorting_and_sections(self):
        rows = [
            {"name": "Quiet", "website": None, "statusUrl": "u", "online": None, "peak": None},
            {"name": "Small", "website": None, "statusUrl": "u", "online": 5, "peak": None, "engine": "Core3"},
            {"name": "Big|Server", "website": "https://big.example", "statusUrl": "u", "online": 1500, "peak": 1600,
             "engine": "SOE"},
            {"name": "Zeta", "website": None, "statusUrl": None},
            {"name": "alpha", "website": None, "statusUrl": None},
        ]
        body = render(rows, NOW).splitlines()
        self.assertEqual(body[2], "Server | Type | Online | Peak")
        self.assertEqual(body[4], "[BigServer](https://big.example) | SOE | 1,500 | 1,600")
        self.assertEqual(body[5], "Small | Core3 | 5 | –")
        self.assertEqual(body[6], "Quiet | – | no response | –")
        self.assertIn("Not reporting: alpha, Zeta", body)
        self.assertIn("updated 20:45 UTC", body[-1])

    def test_user_text_cannot_inject_markdown(self):
        rows = [{"name": "[Free](https://evil.example)\n# Big", "website": "https://ok.gg/x)(y",
                 "statusUrl": "u", "online": 1, "peak": None, "engine": "[x](https://evil.example)"}]
        line = render(rows, NOW).splitlines()[4]
        self.assertEqual(line, "Free(https://evil.example) Big | – | 1 | –")


if __name__ == "__main__":
    unittest.main()
