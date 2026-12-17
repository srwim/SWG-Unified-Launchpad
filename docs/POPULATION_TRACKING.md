# Show your server's population on r/swg

The r/swg sidebar lists live player counts for SWG servers. Adding yours takes
about two minutes and no account anywhere except Reddit.

## 1. Have a status address

You need one of these, reachable from the internet:

**SWGEmu (Core3) servers:** you already have one. Core3's status server
listens on port **44455** by default. Make sure that port is open in your
firewall, and submit `your.login.host:44455`. We read the current count and
the peak since last restart from it.

**Everyone else (SWG Source, Holocore, custom):** publish a small JSON file
over https that your server or a cron job keeps current:

```json
{ "online": 142, "peak": 310 }
```

`peak` is optional. Nested JSON works too: we use the first `online`,
`population`, `users` or `connected` number we find. XML with a
`<connected>` or `<online>` element also works.

Example cron job (every 5 minutes, MySQL/MariaDB; adjust the query to your
schema):

```sh
*/5 * * * * mysql -N -e "SELECT JSON_OBJECT('online', COUNT(*)) FROM sessions WHERE active=1" game > /var/www/html/status.json
```

Rules: https only (or a host:port for SWGEmu), a public address, and an
answer within 10 seconds.

## 2. Submit it on Reddit

1. Go to r/swg.
2. Open the subreddit menu (the `...` button near the community name; in
   the Reddit app, the `...` in the top bar).
3. Choose **Add your server to the population tracker** and fill in the form. Pick your server type:
   **Core3** (SWGEmu-based), **SOE** (built on the original SOE source),
   **Holocore**, or **Other**; it's shown in its own column.

Within 15 minutes we test your status address and send you a Reddit message:
either your current count, or what went wrong. Fix the problem and we
message you again as soon as it works; no need to resubmit.

A moderator then approves it and your server appears in the sidebar on the
next refresh (every 15 minutes).

## Changing or removing a listing

Submit the form again with the same server name to change your details;
the listing goes back to review until a moderator approves the change. To
remove it, message the r/swg moderators.

## What gets shown

Server name (linked to your website), server type, current players, and peak. Numbers are
labeled as self-reported. Servers in the Unified Launchpad registry without
a status address are listed as "Not reporting".

## Get listed in the launcher too (optional)

The same form can list your server in the SWG Unified Launchpad, which
patches and starts your client for players. Expand **Launcher listing** and
fill in:

| Field | Example |
|---|---|
| Login server | `login.myserver.com:44453` |
| Client executable | `SWGEmu.exe` |
| Patch file list URL | the list your current launcher downloads: `files.json`, `required2.txt`, or a ROC list |
| Patch files base URL | the folder those files download from, ending in `/` |
| Patch list format | which of the three lists it is |
| Account login | in-game login screen, or the launcher asks for username and password |

New servers need the first four. **Links and details** (era, description,
Discord, registration and password-reset pages, news feed, banner image) are
optional and fill out your server card.

After a moderator approves your submission, a pull request with your launcher
entry is opened on GitHub for review; you get a Reddit message when it's
waiting, and again when you're live in the launcher. If your server is
already in the launcher, what you fill in updates its existing entry the same
way, including your status address, so the player count in the launcher
matches the sidebar.
