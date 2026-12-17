"""Turn approved r/swg form submissions into launcher registry changes.

For each approved submission:
  - its website matches a registry server: that server's manifest gets the
    details the owner filled in (status address, links, patch info, ...)
  - otherwise, with login + executable + patch list + patch base: a new
    manifest and registry entry
  - otherwise: sidebar only

Every change goes on its own branch, reddit/<serverId>, with a pull request,
so login and patch URLs are reviewed on GitHub before any launcher uses them.
sync() returns {submission id: status text}; the Devvit app messages the
owner whenever that text changes.

Runs inside the GitHub Action (needs git push rights and the gh CLI).
"""
import copy
import json
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import urlparse

import validate_manifest as vm

ROOT = Path(__file__).resolve().parent.parent
RAW_URL = "https://raw.githubusercontent.com/srwim/SWG-Unified-Launchpad/main/registry/manifests/{}.json"
REQUIRED = {"login": "login server", "executable": "client executable",
            "patchManifest": "patch file list URL", "patchBase": "patch files base URL"}
BOT = ["-c", "user.name=github-actions[bot]",
       "-c", "user.email=41898237+github-actions[bot]@users.noreply.github.com"]


def _host(url):
    h = (urlparse(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def server_id(text):
    ascii_ = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")[:64]


def _put(d, path, value):
    *parents, leaf = path.split(".")
    for p in parents:
        d = d.setdefault(p, {})
    d[leaf] = value


def build_manifest(sub, sid, existing):
    """Existing manifest (or a fresh one) with the owner's fields applied."""
    l = sub.get("launcher") or {}
    if existing:
        m = copy.deepcopy(existing)
    else:
        m = {"manifestVersion": 1, "serverId": sid, "name": sub["name"], "description": "", "era": "",
             "engine": "Other", "website": sub["website"],
             "client": {"executable": "", "arguments": "", "allowMultiInstance": True},
             "auth": {"mode": "none"}}
    _put(m, "statusUrl", sub["status"])
    if sub.get("engine") in vm.ENGINES:
        _put(m, "engine", sub["engine"])
    simple = {"description": "description", "era": "era", "discord": "discord", "newsUrl": "newsUrl",
              "bannerUrl": "bannerUrl", "executable": "client.executable", "authMode": "auth.mode",
              "registerUrl": "auth.registerUrl", "passwordResetUrl": "auth.passwordResetUrl",
              "patchManifest": "files.fileManifestUrl", "patchBase": "files.baseUrl"}
    for key, path in simple.items():
        if l.get(key):
            _put(m, path, l[key])
    if l.get("login"):
        host, port = l["login"].rsplit(":", 1)
        _put(m, "login", {"host": host, "port": int(port)})
    if l.get("patchFormat") == "launchpad":
        m.get("files", {}).pop("format", None)  # launchpad is the default
    elif l.get("patchFormat"):
        _put(m, "files.format", l["patchFormat"])
    return m


def validation_errors(name, manifest):
    vm.errors.clear()
    vm.warnings.clear()
    vm.check_manifest(name, manifest, offline=True)
    return [e.split(": ", 1)[-1] for e in vm.errors]


def plan(sub, root=ROOT):
    """Return (serverId, {path: dict}, None) for a change, or (None, None, status)."""
    reg = json.loads((root / "registry/registry.json").read_text(encoding="utf-8-sig"))
    manifests = {}
    for s in reg["servers"]:
        p = root / "registry/manifests" / f"{s['serverId']}.json"
        if p.is_file():
            manifests[s["serverId"]] = json.loads(p.read_text(encoding="utf-8-sig"))

    match = next((sid for sid, m in manifests.items() if _host(m.get("website")) == _host(sub["website"])), None)
    l = sub.get("launcher") or {}
    if match:
        sid, existing = match, manifests[match]
    else:
        missing = [label for key, label in REQUIRED.items() if not l.get(key)]
        if missing:
            return None, None, ("sidebar only. To be listed in the launcher too, add: " + ", ".join(missing) + ".")
        sid, existing = server_id(sub["id"]), None
        if not vm.SERVER_ID_RE.match(sid) or sid in manifests or len(sid) < 2:
            return None, None, f"can't create launcher ID \"{sid}\" (taken or invalid); message the r/swg mods."

    manifest = build_manifest(sub, sid, existing)
    if errs := validation_errors(f"{sid}.json", manifest):
        return None, None, "launcher details need fixing: " + "; ".join(errs)

    files = {f"registry/manifests/{sid}.json": manifest}
    if not existing:
        new_reg = copy.deepcopy(reg)
        new_reg["servers"].append({"serverId": sid, "name": sub["name"],
                                   "manifestUrl": RAW_URL.format(sid), "status": "verified"})
        files["registry/registry.json"] = new_reg
    return sid, files, None


# ---------- git / GitHub ----------

def _git(root, *args, check=True):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=check).stdout


def _gh(root, *args):
    return subprocess.run(["gh", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def _json_at(root, ref, path):
    out = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{path}"], capture_output=True, text=True)
    try:
        return json.loads(out.stdout) if out.returncode == 0 else None
    except ValueError:
        return None


def _same(root, ref, files):
    return all(_json_at(root, ref, p) == content for p, content in files.items())


def propose(sid, files, title, body, root=ROOT, gh=_gh):
    """Make sure a PR carrying exactly `files` exists; return a status line.

    Idempotent: re-running with the same files does nothing, so the Action can
    call this every 15 minutes. A PR the mods closed stays closed until the
    owner submits different details."""
    if _same(root, "origin/main", files):
        return "listed in the launcher."
    branch = f"reddit/{sid}"
    _git(root, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}", check=False)
    prs = json.loads(gh(root, "pr", "list", "--head", branch, "--state", "all",
                        "--json", "number,state", "--limit", "1") or "[]")
    if _same(root, f"origin/{branch}", files) and prs:
        n, state = prs[0]["number"], prs[0]["state"]
        if state == "OPEN":
            return f"waiting for review on GitHub (pull request #{n})."
        if state == "CLOSED":
            return f"declined on GitHub (pull request #{n}); message the r/swg mods for details."
        # MERGED but main has moved on: fall through and propose again.

    with tempfile.TemporaryDirectory() as wt:
        _git(root, "worktree", "add", "--quiet", "-B", branch, wt, "origin/main")
        try:
            for path, content in files.items():
                (Path(wt) / path).write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n",
                                             encoding="utf-8")
            _git(wt, "add", *files)
            _git(wt, *BOT, "commit", "--quiet", "-m", title)
            _git(wt, "push", "--quiet", "--force", "origin", branch)
        finally:
            _git(root, "worktree", "remove", "--force", wt, check=False)

    if prs and prs[0]["state"] == "OPEN":
        return f"waiting for review on GitHub (pull request #{prs[0]['number']})."
    url = gh(root, "pr", "create", "--base", "main", "--head", branch, "--title", title, "--body", body).strip()
    return f"waiting for review on GitHub (pull request #{url.rstrip('/').rsplit('/', 1)[-1]})."


def pr_body(sub, sid, files):
    manifest = files[f"registry/manifests/{sid}.json"]
    new = "registry/registry.json" in files
    return "\n".join([
        f"{'New launcher listing' if new else 'Update'} for **{sid}**, from the r/swg population form "
        "(submission approved by an r/swg mod).",
        "",
        "Before merging, check that the login and patch hosts belong to this server's operator; "
        "the launcher downloads and runs what the patch list names.",
        "",
        "Offline validation passed. Resulting manifest:",
        "",
        "```json",
        json.dumps(manifest, indent=2, ensure_ascii=False),
        "```",
    ])


def sync(submissions, root=ROOT, gh=_gh):
    statuses = {}
    for sub in submissions:
        if sub.get("state") != "approved":
            continue
        try:
            sid, files, status = plan(sub, root)
            if files:
                title = f"Registry: {'add' if 'registry/registry.json' in files else 'update'} {sid} (r/swg form)"
                status = propose(sid, files, title, pr_body(sub, sid, files), root, gh)
        except Exception as e:  # one bad submission must not stop the rest
            print(f"  sync {sub.get('id')}: {e}")
            continue  # no status: the owner isn't messaged about our own failures
        statuses[sub["id"]] = status
    return statuses
