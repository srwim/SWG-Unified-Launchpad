#!/usr/bin/env python3
"""Poll every tracked server and push a population table to the r/swg Devvit
app, which writes it to the sidebar widget, the old-Reddit sidebar, and the
wiki.

Servers come from two places:
  - registry/manifests/*.json with a statusUrl (launcher listings)
  - submissions made through the r/swg "Add your server" form, fetched from
    the Devvit app. Approved ones are shown; pending ones are only tested,
    and the result goes back to the app so the submitter gets a message.

    python tools/population_push.py --dry-run     # registry only, print markdown

Pushing needs DEVVIT_ENDPOINT (the app's /external/ base URL, ending in a slash)
and DEVVIT_TOKEN (a managed token from the app's Developer Settings).

Accounts and characters are different units (one account can have several
characters online), so they are never ranked against each other or converted.
"online" is still parsed like SwgLaunchpad.Core/Services/PopulationService.cs,
which is all the launcher reads.
"""
import ipaddress
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SwgLaunchpad-Population/1.0"
ONLINE_KEYS = ("online", "population", "users", "connected")
PEAK_KEYS = ("max", "peak", "highest_population")
GUIDE_URL = "https://github.com/srwim/SWG-Unified-Launchpad/blob/main/docs/POPULATION_TRACKING.md"
MAX_MARKDOWN = 9000  # ponytail: matches the Devvit app's input cap
MAX_BODY = 1 << 20
HOST_PORT_RE = re.compile(r"^([A-Za-z0-9.-]+):(\d{1,5})$")
# Characters that could break the table or inject markdown; names are user-supplied.
UNSAFE = re.compile(r"[\[\]|*_~^`\\<>#\r\n]")
SAFE_URL = re.compile(r"^https://[^\s()\[\]<>]+$")
ENGINES = ("Core3", "Source", "Holocore", "Other")  # "engine" in manifests and the form


# ---------- parsing ----------

def _count(v):
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _find_json(el, keys):
    """Depth-first: first matching key at the shallowest level wins (same as the launcher)."""
    if isinstance(el, dict):
        for k in keys:
            if k in el and not isinstance(el[k], bool) and (n := _count(el[k])) is not None:
                return n
        children = el.values()
    elif isinstance(el, list):
        children = el
    else:
        return None
    for child in children:
        if (n := _find_json(child, keys)) is not None:
            return n
    return None


def parse_status(body):
    """Return {accounts, characters, online, peak}; any may be None.
    "online" is a count whose unit the server doesn't state."""
    out = dict.fromkeys(("accounts", "characters", "online", "peak"))
    body = body.lstrip()
    if body.startswith(("{", "[")):
        try:
            doc = json.loads(body)
        except ValueError:
            return out
        if isinstance(doc, dict):
            # Top level only: a nested "accounts" is as likely to be a registration total.
            for k in ("accounts", "characters"):
                if not isinstance(doc.get(k), bool):
                    out[k] = _count(doc.get(k))
        out.update(online=_find_json(doc, ONLINE_KEYS), peak=_find_json(doc, PEAK_KEYS))
        return out
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return out
    # Core3's StatusServer: <connected> is one per logged-in character, AFK included.
    unit = "characters" if root.tag.split("}")[-1].lower() == "zoneserver" else "online"
    for el in root.iter():
        name = el.tag.split("}")[-1].lower()
        if out[unit] is None and name in ONLINE_KEYS:
            raw = el.get("connected") or el.get("count")
            # Only leaf text: SWGEmu's <users> wraps <connected>/<cap>/<max>.
            if raw is None and len(el) == 0:
                raw = el.text
            out[unit] = _count(raw)
        elif out["peak"] is None and name == "max":  # SWGEmu: max online since restart
            out["peak"] = _count(el.text)
    return out


def headline(r):
    """The one number to report back to the owner: accounts if we have them."""
    return next((r[k] for k in ("accounts", "characters", "online") if r.get(k) is not None), None)


# ---------- fetching ----------

def check_public(host):
    """Refuse hosts that resolve to private, loopback or link-local addresses:
    status addresses are user-supplied and the Action must not probe its own network."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise ValueError(f"can't resolve {host}") from e
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError(f"{host} is not a public address")


class _GuardedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urlparse(newurl)
        if u.scheme != "https":
            raise urllib.error.URLError(f"redirect to non-https {newurl}")
        check_public(u.hostname or "")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_GuardedRedirects)


def _read_url(url):
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("status URL must be https")
    check_public(u.hostname)
    # ponytail: check-then-connect leaves a DNS-rebinding window; fine for an
    # ephemeral runner with no secrets in the request. Pin the IP if that changes.
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with _opener.open(req, timeout=10) as r:
        return r.read(MAX_BODY).decode("utf-8", "replace")


def _read_port(host, port):
    """SWGEmu's status server: connect, it writes XML and hangs up."""
    check_public(host)
    chunks, size = [], 0
    with socket.create_connection((host, port), timeout=10) as s:
        try:
            while size < MAX_BODY and (chunk := s.recv(65536)):
                chunks.append(chunk)
                size += len(chunk)
        except socket.timeout:
            if not chunks:
                raise
    return b"".join(chunks).decode("utf-8", "replace")


def fetch_status(address):
    """Return (counts, error). address is an https URL or host:port; counts is {} on error."""
    try:
        if m := HOST_PORT_RE.match(address):
            port = int(m[2])
            if not 0 < port < 65536:
                raise ValueError("port out of range")
            body = _read_port(m[1], port)
        else:
            body = _read_url(address)
    except Exception as e:
        return {}, str(e)[:200] or type(e).__name__
    counts = parse_status(body)
    if headline(counts) is None:
        return {}, "connected, but found no player count in the response"
    accounts = counts["accounts"]
    characters = counts["characters"] if counts["characters"] is not None else counts["online"]
    if accounts is not None and characters is not None and accounts > characters:
        return {}, "accounts is higher than characters; both must count who is online right now"
    return counts, None


# ---------- data ----------

def _host(url):
    h = (urlparse(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def load_registry():
    reg = json.loads((ROOT / "registry/registry.json").read_text(encoding="utf-8-sig"))
    out = []
    for s in reg["servers"]:
        path = ROOT / "registry/manifests" / f"{s['serverId']}.json"
        m = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
        out.append({"name": s["name"], "website": m.get("website"), "statusUrl": m.get("statusUrl"),
                    "engine": m.get("engine")})
    return out


def rename_soe(submissions):
    """The published Devvit app (0.0.3) still sends "SOE", the old name for "Source".
    ponytail: delete once a version with the new form option is installed everywhere."""
    for s in submissions:
        if s.get("engine") == "SOE":
            s["engine"] = "Source"
    return submissions


def merge(rows, submissions):
    """Fold form submissions into the registry rows.

    An approved submission whose website matches a registry server fills in
    (or replaces) that server's status address; otherwise it becomes a
    population-only row. Pending submissions are returned separately: tested,
    never shown. Returns (rows, pending)."""
    by_host = {_host(r["website"]): r for r in rows if r.get("website")}
    pending = []
    for s in submissions:
        if not all(isinstance(s.get(k), str) and s[k] for k in ("id", "name", "website", "status", "state")):
            continue
        if s["state"] == "pending":
            pending.append({"id": s["id"], "name": s["name"], "statusUrl": s["status"]})
        elif s["state"] == "approved":
            target = by_host.get(_host(s["website"]))
            if target is None:
                target = {"name": s["name"], "website": s["website"]}
                rows.append(target)
            target.update(statusUrl=s["status"], id=s["id"])
            if s.get("engine") in ENGINES:
                target["engine"] = s["engine"]
    return rows, pending


def _cell(text):
    return UNSAFE.sub("", text).strip()


def render(rows, now):
    """rows: [{name, website, statusUrl, accounts, characters, online, peak}] -> sidebar markdown.
    Servers that report accounts are ranked by them; the rest get their own table."""
    def link(r):
        name = _cell(r["name"])
        site = r.get("website") or ""
        return f"[{name}]({site})" if SAFE_URL.match(site) else name

    def num(n):
        return "–" if n is None else f"{n:,}"

    def engine(r):
        return r.get("engine") if r.get("engine") in ENGINES else "–"

    def names(rs):
        return ", ".join(link(r) for r in sorted(rs, key=lambda r: r["name"].lower()))

    def ranked(rs):
        return sorted(rs, key=lambda r: (-headline(r), r["name"].lower()))

    tracked = [r for r in rows if r.get("statusUrl")]
    counted = [r for r in tracked if headline(r) is not None]
    by_account = ranked(r for r in counted if r.get("accounts") is not None)
    other = ranked(r for r in counted if r.get("accounts") is None)
    down = [r for r in tracked if headline(r) is None]
    silent = [r for r in rows if not r.get("statusUrl")]

    lines = ["**Live server population**"]
    if by_account:
        lines += ["", "Server | Type | Accounts | Characters", ":--|:--|--:|--:"]
        for r in by_account:
            chars = r["characters"] if r.get("characters") is not None else r.get("online")
            lines.append(f"{link(r)} | {engine(r)} | {num(r['accounts'])} | {num(chars)}")
    if other:
        lines += ["", "**Accounts not reported** (don't compare with the accounts above)" if by_account
                  else "**Accounts not reported**",
                  "", "Server | Type | Characters | Peak", ":--|:--|--:|--:"]
        for r in other:
            mark = "†" if r.get("characters") is None else ""
            lines.append(f"{link(r)} | {engine(r)} | {num(headline(r))}{mark} | {num(r.get('peak'))}")
        if any(r.get("characters") is None for r in other):
            lines += ["", "† server doesn't say if this is accounts or characters"]
    if not counted:
        lines += ["", "No servers reporting yet"]
    if down:
        lines += ["", "No response: " + names(down)]
    if silent:
        lines += ["", "Not reporting: " + names(silent)]
    lines += ["", f"[Add your server]({GUIDE_URL}) · "
                  f"^(updated {now:%H:%M} UTC; self-reported; one player can have several characters or accounts online)"]
    return "\n".join(lines)


# ---------- Devvit ----------

def devvit(path, payload):
    base, token = os.environ.get("DEVVIT_ENDPOINT"), os.environ.get("DEVVIT_TOKEN")
    if not (base and token):
        sys.exit("DEVVIT_ENDPOINT and DEVVIT_TOKEN must be set (or use --dry-run)")
    req = urllib.request.Request(
        base.rstrip("/") + "/" + path, data=json.dumps(payload).encode(), method="POST",
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read(MAX_BODY) or b"null")
    except urllib.error.HTTPError as e:
        sys.exit(f"{path} failed: {e.code} {e.read(2000).decode('utf-8', 'replace')}")


def main():
    dry = "--dry-run" in sys.argv
    submissions = [] if dry else rename_soe((devvit("servers", {}) or {}).get("servers", []))
    rows, pending = merge(load_registry(), submissions)

    targets = [r for r in rows + pending if r.get("statusUrl")]
    with ThreadPoolExecutor(8) as pool:
        for r, (counts, error) in zip(targets, pool.map(fetch_status, (t["statusUrl"] for t in targets))):
            r.update(counts, error=error)
            if error:
                print(f"  {r['name']}: {error}", file=sys.stderr)

    md = render(rows, datetime.now(timezone.utc))
    if len(md) > MAX_MARKDOWN:
        sys.exit(f"rendered table is {len(md)} chars; over the {MAX_MARKDOWN} cap")
    print(md)
    if not dry:
        # The peak's unit is unknown once accounts are the headline, so leave it out.
        checks = {t["id"]: {"online": headline(t), "error": t["error"],
                            "peak": t.get("peak") if t.get("accounts") is None else None}
                  for t in targets if t.get("id")}
        try:  # registry PRs are a bonus; never let them block the sidebar
            import reddit_sync
            for sid, status in reddit_sync.sync(submissions).items():
                if sid in checks:
                    checks[sid]["launcher"] = status
        except Exception as e:
            print(f"registry sync failed: {e}", file=sys.stderr)
        print(devvit("population", {"markdown": md, "checks": checks}))


if __name__ == "__main__":
    main()
