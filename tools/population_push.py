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

Parsing mirrors SwgLaunchpad.Core/Services/PopulationService.cs so a number
shown in the launcher and on the subreddit always agree.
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
ENGINES = ("Core3", "SOE", "Holocore", "Other")  # "engine" in manifests and the form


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
    """Return (online, peak) from a status document; either may be None."""
    body = body.lstrip()
    if body.startswith(("{", "[")):
        try:
            doc = json.loads(body)
        except ValueError:
            return None, None
        return _find_json(doc, ONLINE_KEYS), _find_json(doc, PEAK_KEYS)
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None, None
    online = peak = None
    for el in root.iter():
        name = el.tag.split("}")[-1].lower()
        if online is None and name in ONLINE_KEYS:
            raw = el.get("connected") or el.get("count")
            # Only leaf text: SWGEmu's <users> wraps <connected>/<cap>/<max>.
            if raw is None and len(el) == 0:
                raw = el.text
            online = _count(raw)
        elif peak is None and name == "max":  # SWGEmu: max online since restart
            peak = _count(el.text)
    return online, peak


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
    """Return (online, peak, error). address is an https URL or host:port."""
    try:
        if m := HOST_PORT_RE.match(address):
            port = int(m[2])
            if not 0 < port < 65536:
                raise ValueError("port out of range")
            body = _read_port(m[1], port)
        else:
            body = _read_url(address)
    except Exception as e:
        return None, None, str(e)[:200] or type(e).__name__
    online, peak = parse_status(body)
    if online is None:
        return None, None, "connected, but found no player count in the response"
    return online, peak, None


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
    """rows: [{name, website, statusUrl, online, peak}] -> sidebar markdown."""
    def link(r):
        name = _cell(r["name"])
        site = r.get("website") or ""
        return f"[{name}]({site})" if SAFE_URL.match(site) else name

    reporting = [r for r in rows if r.get("statusUrl")]
    silent = sorted((r for r in rows if not r.get("statusUrl")), key=lambda r: r["name"].lower())
    reporting.sort(key=lambda r: (r.get("online") is None, -(r.get("online") or 0), r["name"].lower()))

    lines = ["**Live server population**", "", "Server | Type | Online | Peak", ":--|:--|--:|--:"]
    for r in reporting:
        engine = r.get("engine") if r.get("engine") in ENGINES else "–"
        online = "no response" if r.get("online") is None else f"{r['online']:,}"
        peak = "–" if r.get("peak") is None else f"{r['peak']:,}"
        lines.append(f"{link(r)} | {engine} | {online} | {peak}")
    if not reporting:
        lines.append("No servers reporting yet | | |")
    if silent:
        lines += ["", "Not reporting: " + ", ".join(link(r) for r in silent)]
    lines += ["", f"[Add your server]({GUIDE_URL}) · "
                  f"^(updated {now:%H:%M} UTC; self-reported; peak usually since last restart)"]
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
    submissions = [] if dry else (devvit("servers", {}) or {}).get("servers", [])
    rows, pending = merge(load_registry(), submissions)

    targets = [r for r in rows + pending if r.get("statusUrl")]
    with ThreadPoolExecutor(8) as pool:
        for r, (online, peak, error) in zip(targets, pool.map(fetch_status, (t["statusUrl"] for t in targets))):
            r.update(online=online, peak=peak, error=error)
            if error:
                print(f"  {r['name']}: {error}", file=sys.stderr)

    md = render(rows, datetime.now(timezone.utc))
    if len(md) > MAX_MARKDOWN:
        sys.exit(f"rendered table is {len(md)} chars; over the {MAX_MARKDOWN} cap")
    print(md)
    if not dry:
        checks = {t["id"]: {"online": t["online"], "peak": t["peak"], "error": t["error"]}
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
