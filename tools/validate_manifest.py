#!/usr/bin/env python3
"""Validate SWG Unified Launchpad server manifests and the registry.

Server operators: check your manifest before submitting —

    python validate_manifest.py https://patch.yourserver.org/manifest.json

Moderators / CI: validate local files without hitting live servers —

    python validate_manifest.py --offline registry/registry.json registry/manifests/*.json

Accepts any mix of URLs and file paths; auto-detects registry vs manifest.
Exit code 0 = no errors (warnings allowed), 1 = errors.
"""
import json
import re
import sys
import urllib.request
from pathlib import Path

SERVER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
HOST_PORT_RE = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+:([1-9]\d{0,4})$")
ERAS = {"Pre-CU", "CU", "NGE"}
ENGINES = {"Core3", "Source", "Holocore", "Other"}
FORMATS = {"required2", "roc", "swglegends"}
# ponytail: browser UA prefix — some patch hosts sit behind Cloudflare rules
# that reject bare product tokens (mirrors RegistryClient.cs).
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SwgLaunchpad-Validator/1.0"

errors, warnings = [], []


def err(src, msg):  errors.append(f"ERROR   {src}: {msg}")
def warn(src, msg): warnings.append(f"warning {src}: {msg}")


def fetch(url, limit=10 << 20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(limit)


def load(source):
    if source.startswith(("http://", "https://")):
        return json.loads(fetch(source))
    return json.loads(Path(source).read_text(encoding="utf-8-sig"))


def check_url(src, field, value, required=False):
    if not value:
        if required:
            err(src, f"{field} is required")
        return
    if value.startswith("http://"):
        warn(src, f"{field} is http, not https: {value}")
    elif not value.startswith("https://"):
        err(src, f"{field} is not a valid http(s) URL: {value}")


def check_manifest(src, m, offline):
    if m.get("manifestVersion") != 1:
        err(src, f"manifestVersion must be 1, got {m.get('manifestVersion')!r}")
    sid = m.get("serverId", "")
    if not SERVER_ID_RE.match(sid):
        err(src, f"serverId must be lowercase letters/digits/hyphens, got {sid!r}")
    if not m.get("name"):
        err(src, "name is required")
    era = m.get("era", "")
    if era and not all(t.strip() in ERAS for t in era.split("/")):
        warn(src, f"era should combine Pre-CU / CU / NGE, got {era!r}")
    if "engine" in m and m["engine"] not in ENGINES:
        err(src, f"engine must be one of {sorted(ENGINES)}, got {m['engine']!r}")
    for f in ("website", "discord", "bannerUrl", "newsUrl"):
        check_url(src, f, m.get(f))
    status = m.get("statusUrl")
    hp = HOST_PORT_RE.match(status or "")  # host:port = SWGEmu status server
    if hp and int(hp[2]) > 65535:
        err(src, f"statusUrl port out of range: {status}")
    elif status and not hp:
        check_url(src, "statusUrl", status)

    login = m.get("login") or {}
    if not login.get("host"):
        err(src, "login.host is required")
    port = login.get("port")
    if not (isinstance(port, int) and 0 < port < 65536):
        err(src, f"login.port must be 1-65535, got {port!r}")

    if not (m.get("client") or {}).get("executable"):
        err(src, "client.executable is required")

    files = m.get("files") or {}
    check_url(src, "files.baseUrl", files.get("baseUrl"), required=True)
    check_url(src, "files.fileManifestUrl", files.get("fileManifestUrl"), required=True)
    fmt = files.get("format")
    if fmt is not None and fmt not in FORMATS:
        err(src, f"files.format must be one of {sorted(FORMATS)}, got {fmt!r}")
    for u in files.get("extraManifestUrls") or []:
        check_url(src, "files.extraManifestUrls", u)

    auth = m.get("auth") or {}
    mode = auth.get("mode", "none")
    if mode not in ("none", "launcher"):
        err(src, f"auth.mode must be 'none' or 'launcher', got {mode!r}")
    for f in ("registerUrl", "passwordResetUrl", "loginUrl"):
        check_url(src, f"auth.{f}", auth.get(f))

    if offline or not files.get("fileManifestUrl"):
        return
    # Live check: fetch the file manifest; parse it only for the native format.
    try:
        body = fetch(files["fileManifestUrl"])
    except Exception as e:
        err(src, f"files.fileManifestUrl unreachable: {e}")
        return
    if fmt is None:
        try:
            entries = json.loads(body).get("files", [])
        except Exception as e:
            err(src, f"files.json is not valid JSON: {e}")
            return
        if not entries:
            err(src, "files.json lists no files")
        for i, f in enumerate(entries):
            p = f.get("path", "")
            if not p or p.startswith(("/", "\\")) or ".." in p:
                err(src, f"files[{i}].path unsafe or missing: {p!r}")
            if not SHA256_RE.match(f.get("sha256", "")):
                err(src, f"files[{i}].sha256 is not a 64-char hex hash")
            if not isinstance(f.get("size"), int) or f["size"] < 0:
                err(src, f"files[{i}].size must be a non-negative integer")
    else:
        # ponytail: format parsers live in the launcher (C#); duplicating them
        # here is a divergence farm. Reachable + non-empty is the lazy check.
        print(f"  {src}: fetched {fmt} manifest ({len(body):,} bytes) — "
              f"format parsed by the launcher, not re-validated here")
        if not body.strip():
            err(src, "file manifest is empty")


def check_registry(src, reg, offline):
    servers = reg.get("servers")
    if not isinstance(servers, list):  # empty is fine: nothing listed yet
        err(src, "servers must be a list")
        return
    seen = set()
    for i, s in enumerate(servers):
        who = f"{src}#servers[{i}]"
        sid = s.get("serverId", "")
        if not SERVER_ID_RE.match(sid):
            err(who, f"bad serverId {sid!r}")
        if sid in seen:
            err(who, f"duplicate serverId {sid!r}")
        seen.add(sid)
        if not s.get("name"):
            err(who, "name is required")
        check_url(who, "manifestUrl", s.get("manifestUrl"), required=True)
        # Registry entries pointing at this repo must have the file on disk.
        url = s.get("manifestUrl", "")
        marker = "/registry/manifests/"
        if marker in url:
            local = Path(src).parent / "manifests" / url.split(marker)[1]
            if not local.is_file():
                err(who, f"manifest file missing from repo: {local}")


def main():
    args = [a for a in sys.argv[1:] if a != "--offline"]
    offline = "--offline" in sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    for source in args:
        try:
            doc = load(source)
        except Exception as e:
            err(source, f"could not load: {e}")
            continue
        if "servers" in doc:
            check_registry(source, doc, offline)
        else:
            check_manifest(source, doc, offline)
    for w in warnings:
        print(w)
    for e in errors:
        print(e)
    print(f"{len(args)} file(s): {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
