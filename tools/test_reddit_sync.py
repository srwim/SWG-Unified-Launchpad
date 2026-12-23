import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import reddit_sync as rs  # noqa: E402

EXISTING = {
    "manifestVersion": 1, "serverId": "resto", "name": "Resto", "description": "d", "era": "CU",
    "website": "https://swgr.org",
    "login": {"host": "login.swgr.org", "port": 44453},
    "client": {"executable": "SwgClient_r.exe", "arguments": "", "allowMultiInstance": True},
    "files": {"baseUrl": "https://patch.swgr.org/files/", "fileManifestUrl": "https://patch.swgr.org/files.json"},
    "auth": {"mode": "launcher"},
}
FULL = {"login": "login.newbie.gg:44453", "executable": "SWGEmu.exe",
        "patchManifest": "https://patch.newbie.gg/required2.txt", "patchBase": "https://patch.newbie.gg/",
        "patchFormat": "required2", "era": "Pre-CU"}


def sub(**kw):
    base = {"id": "newbie", "name": "Newbie", "website": "https://newbie.gg",
            "status": "login.newbie.gg:44455", "engine": "Core3", "state": "approved", "launcher": {}}
    base.update(kw)
    return base


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


class Repo:
    """A throwaway clone with an 'origin' that holds a minimal registry."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.origin, self.root = base / "origin.git", base / "work"
        git(base, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        git(base, "clone", "--quiet", str(self.origin), str(self.root))
        (self.root / "registry/manifests").mkdir(parents=True)
        reg = {"registryVersion": 1, "servers": [
            {"serverId": "resto", "name": "Resto", "manifestUrl": rs.RAW_URL.format("resto"), "status": "verified"}]}
        (self.root / "registry/registry.json").write_text(json.dumps(reg, indent=2) + "\n")
        (self.root / "registry/manifests/resto.json").write_text(json.dumps(EXISTING, indent=2) + "\n")
        git(self.root, "add", ".")
        git(self.root, *rs.BOT, "commit", "--quiet", "-m", "init")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")
        git(self.root, "fetch", "--quiet", "origin")


class FakeGh:
    def __init__(self):
        self.prs = []  # newest first: {"number", "state"}
        self.created = 0

    def __call__(self, root, *args):
        if args[:2] == ("pr", "list"):
            return json.dumps(self.prs[:1])
        if args[:2] == ("pr", "create"):
            self.created += 1
            n = 10 + self.created
            self.prs.insert(0, {"number": n, "state": "OPEN"})
            return f"https://github.com/o/r/pull/{n}\n"
        raise AssertionError(args)


class Plan(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.root = self.repo.root

    def tearDown(self):
        self.repo.tmp.cleanup()

    def test_population_only(self):
        sid, files, status = rs.plan(sub(), self.root)
        self.assertIsNone(files)
        self.assertIn("login server, client executable, patch file list URL, patch files base URL", status)

    def test_new_server_gets_manifest_and_registry_entry(self):
        sid, files, status = rs.plan(sub(launcher=FULL), self.root)
        self.assertIsNone(status)
        m = files["registry/manifests/newbie.json"]
        self.assertEqual(m["login"], {"host": "login.newbie.gg", "port": 44453})
        self.assertEqual(m["files"], {"fileManifestUrl": "https://patch.newbie.gg/required2.txt",
                                      "baseUrl": "https://patch.newbie.gg/", "format": "required2"})
        self.assertEqual(m["statusUrl"], "login.newbie.gg:44455")
        self.assertEqual(m["engine"], "Core3")
        self.assertEqual(rs.validation_errors("x", {**m, "engine": "NGE"})[-1], "engine must be one of "
                         "['Core3', 'Holocore', 'Other', 'Source'], got 'NGE'")
        self.assertEqual(files["registry/registry.json"]["servers"][-1]["serverId"], "newbie")

    def test_existing_server_matched_by_website_keeps_other_fields(self):
        s = sub(id="restoration", name="Restoration", website="https://www.swgr.org/",
                status="https://swgr.org/status.json", launcher={"discord": "https://discord.gg/swgr"})
        sid, files, _ = rs.plan(s, self.root)
        self.assertEqual(sid, "resto")
        self.assertEqual(list(files), ["registry/manifests/resto.json"])
        m = files["registry/manifests/resto.json"]
        self.assertEqual(m["statusUrl"], "https://swgr.org/status.json")
        self.assertEqual(m["discord"], "https://discord.gg/swgr")
        self.assertEqual(m["name"], "Resto")  # mods own the display name
        self.assertEqual(m["auth"], {"mode": "launcher"})

    def test_launchpad_format_drops_format_key(self):
        s = sub(website="https://swgr.org", launcher={"patchFormat": "launchpad"})
        _, files, _ = rs.plan(s, self.root)
        self.assertNotIn("format", files["registry/manifests/resto.json"]["files"])

    def test_id_collision(self):
        s = sub(id="resto", website="https://other.gg", launcher=FULL)
        self.assertIn("taken or invalid", rs.plan(s, self.root)[2])


class Propose(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.gh = FakeGh()

    def tearDown(self):
        self.repo.tmp.cleanup()

    def run_sync(self, s):
        return rs.sync([s], self.repo.root, self.gh)[s["id"]]

    def test_opens_one_pr_and_stays_quiet_on_reruns(self):
        s = sub(launcher=FULL)
        self.assertIn("pull request #11", self.run_sync(s))
        self.assertIn("pull request #11", self.run_sync(s))
        self.assertEqual(self.gh.created, 1)
        branch_file = subprocess.run(
            ["git", "-C", str(self.repo.origin), "show", "reddit/newbie:registry/manifests/newbie.json"],
            capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(branch_file)["serverId"], "newbie")

    def test_declined_pr_is_not_reopened_until_details_change(self):
        s = sub(launcher=FULL)
        self.run_sync(s)
        self.gh.prs[0]["state"] = "CLOSED"
        self.assertIn("declined", self.run_sync(s))
        self.assertEqual(self.gh.created, 1)
        changed = sub(launcher={**FULL, "era": "CU"})
        self.assertIn("pull request #12", self.run_sync(changed))

    def test_already_on_main_is_listed(self):
        s = sub(website="https://swgr.org", status=EXISTING.get("statusUrl", ""), launcher={})
        s["status"] = "login.swgr.org:44455"
        self.run_sync(s)  # opens PR adding statusUrl
        git(self.repo.root, "fetch", "--quiet", "origin")
        git(self.repo.root, "checkout", "--quiet", "-B", "main", "origin/main")
        git(self.repo.root, "merge", "--quiet", "--ff-only", "origin/reddit/resto")
        git(self.repo.root, "push", "--quiet", "origin", "main")
        git(self.repo.root, "fetch", "--quiet", "origin")
        self.assertEqual(self.run_sync(s), "listed in the launcher.")

    def test_skips_pending(self):
        self.assertEqual(rs.sync([sub(state="pending", launcher=FULL)], self.repo.root, self.gh), {})


if __name__ == "__main__":
    unittest.main()
