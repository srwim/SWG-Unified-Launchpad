# Listing your server on the SWG Unified Launchpad

Getting your server into the launcher takes three things: host two JSON files, then submit one registry entry. Your players keep every capability of your current launcher:  patching, login redirection, settings:  through one shared launcher.

## 1. Host your server manifest

Create a `manifest.json` at a stable HTTPS URL you control (your patch server, your website, even a GitHub repo). Template:

```json
{
  "manifestVersion": 1,
  "serverId": "your-server-id",
  "name": "Your Server Name",
  "description": "One or two sentences shown in the server list.",
  "era": "Pre-CU",
  "engine": "Core3",
  "website": "https://yourserver.org",
  "discord": "https://discord.gg/yourserver",
  "bannerUrl": "https://patch.yourserver.org/banner.png",
  "newsUrl": "https://yourserver.org/news.rss",
  "statusUrl": "https://login.yourserver.org/status.xml",
  "login": { "host": "login.yourserver.org", "port": 44453 },
  "client": {
    "executable": "SWGEmu.exe",
    "arguments": "",
    "allowMultiInstance": true
  },
  "files": {
    "baseUrl": "https://patch.yourserver.org/files/",
    "fileManifestUrl": "https://patch.yourserver.org/files.json"
  }
}
```

Rules: `serverId` is permanent (lowercase letters, digits, hyphens):  it names your players' install folder, so pick it once. All URLs must be HTTPS. `era` should be `Pre-CU`, `CU`, or `NGE` (it drives the era filter; dual-galaxy servers can combine, e.g. `"Pre-CU / NGE"`). Set `allowMultiInstance` to `false` if your rules forbid dual-boxing; the launcher will enforce it.

Accounts: if players log in at the in-game login screen (SWGEmu style), omit `auth` or use `"auth": { "mode": "none" }`. If your launcher collects credentials (Legends style), use:

```json
"auth": {
  "mode": "launcher",
  "registerUrl": "https://yourserver.org/register",
  "passwordResetUrl": "https://yourserver.org/reset",
  "loginUrl": "https://yourserver.org/api/login"
}
```

The launcher shows an Account dialog, stores credentials DPAPI-encrypted on the player's PC, optionally validates them against `loginUrl` (POST form `username`/`password`, any 2xx = valid), and substitutes `{username}`/`{password}` placeholders in `client.arguments` at launch if your client accepts credential arguments.

Already listed as a default? The Launchpad ships with a stub entry for every active project from the community server list. Find yours in `registry/manifests/`, fill in your real login host/port and patch URLs, and open a PR to claim it.

`engine` is your server type: `Core3` (SWGEmu-based), `SOE` (original SOE source), `Holocore`, or `Other`; it shows in the r/swg population table.

Optional but recommended: `statusUrl` powers the live player count on your server card. The r/swg table ranks servers by accounts online, so report `accounts` and `characters` as well as `online` if you can: `{ "online": 440, "accounts": 186, "characters": 440 }`; [POPULATION_TRACKING.md](POPULATION_TRACKING.md) explains how. Point it at anything that returns your population:  SWGEmu-style status XML (any element with a `connected`/`count` attribute or named `online`/`population`/`users`) or plain JSON like `{ "online": 142 }`, or `host:port` for an SWGEmu (Core3) status server (the launcher connects to it directly). The same address feeds the live population table in the r/swg sidebar, refreshed every 15 minutes. Add a peak too if you have one (SWGEmu's `<max>`, or JSON `"peak"`/`"max"`) and it shows in the sidebar if you don't report accounts. Servers without a `statusUrl` are listed as not reporting. Not in the launcher, or want an SWGEmu status port instead? See [POPULATION_TRACKING.md](POPULATION_TRACKING.md). `newsUrl` (RSS or Atom) shows your latest headline on the card. Both fail silently if unreachable:  they never block patching.

`bannerUrl` shows on your server card in the launcher: a 3:1 image, ideally a 1200×400 PNG or JPG over https.

## 2. Host your file manifest

`files.json` lists every file your server adds to or changes from the stock SWG 14.1 client:  your .tre files, your client executable, your configs. Players download each file from `baseUrl + path`.

```json
{
  "generated": "2026-06-12T00:00:00Z",
  "files": [
    { "path": "yourserver_main.tre", "size": 48211344, "sha256": "9f86d081884c7d65..." }
  ]
}
```

Don't write this by hand:  run the generator against your patch directory:

```
python tools/generate_file_manifest.py "C:\path\to\your\patch\files" > files.json
```

Regenerate and re-upload `files.json` every time you patch. That's your entire release process; players get the update on next launch. Paths are relative, forward slashes, no `..`:  the launcher rejects manifests that try to write outside the install folder.

Already running a patcher? You probably don't need to host anything new. Set `files.format` to reuse your existing file list as-is: `"required2"` for SWGEmu-Launchpad-style `required2.txt` (`path;size;MD5` lines), `"roc"` for RoC/Awakening-family launcher manifests (`{"required":[{name,size,md5,url}]}`), or `"swglegends"` for the SWG Legends launcher format (`{"patches":{"<key>":{name,type,path,size,checksum}}}`, MD5 checksums, files served individually from a `download.php?file=<path>` endpoint alongside the manifest). If your launcher layers a base-client list under your server files (the common pattern), list those extra sources in `files.extraManifestUrls`:  the launcher unions them, with your primary manifest winning on collisions.

## 3. Submit to the registry

First, check your work — the same validation moderators run:

```
python tools/validate_manifest.py https://patch.yourserver.org/manifest.json
```

Then [open a server submission issue](https://github.com/srwim/SWG-Unified-Launchpad/issues/new?template=submit-server.yml) — name, manifest URL, era, contact, done. Prefer pull requests? Add one entry to `registry.json` directly (CI validates it automatically):

```json
{ "serverId": "your-server-id", "name": "Your Server Name", "manifestUrl": "https://patch.yourserver.org/manifest.json", "status": "verified" }
```

Moderators verify the manifest loads, the hashes check out, and the client connects, then merge. You never need to touch the registry again:  all future updates happen through the two files you host.

Not listed yet, or running a private server? Players can still reach you today: the launcher's "Add server" button accepts your manifest URL directly. Share it in your Discord:  anyone who pastes it gets your server in their list immediately, marked "custom". Registry listing just makes you visible to everyone by default.

## What players experience

They pick your server in the launcher; it creates an isolated folder for your server (stock client files are hard-linked from a shared base install, so your server costs them only your custom files), downloads your files with hash verification, writes `login.cfg` pointing at your login server, and launches your executable from that folder. Settings are per-server. Other servers' files can never collide with yours.

## Delisting

Registry entries can be removed by the moderators at any time (broken manifests, malicious files, community standards). Removal only hides the server from the list:  players' installed folders are untouched.
