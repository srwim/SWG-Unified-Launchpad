# Show your server's population on r/swg

The r/swg sidebar lists live player counts for SWG servers. Adding yours takes
about two minutes and no account anywhere except Reddit.

## 1. Have a status address

The table ranks servers by **accounts online**. Characters online are shown
beside them, but are never used to rank: one player can have several
characters logged in, and each server allows a different number.

Report both if you can. Servers that don't report accounts are listed in a
separate table below.

- **accounts**: distinct accounts with at least one character online right now
- **characters**: characters online right now, AFK included

Only live, in-game counts are allowed. Don't send:

- Discord members, online or total
- registered accounts or characters created
- unique logins over a day, week or month
- estimates, or numbers typed in by hand

Moderators check submissions against this and remove listings that break it.

### SWGEmu (Core3) servers

**Quickest:** Core3's status server listens on port **44455** by default.
Make sure that port is open in your firewall, and submit
`your.login.host:44455`. It only reports characters, so you'll be in the
"accounts not reported" table.

**To be ranked by accounts:** Core3 already counts them, and writes them to
`log/who.json` on every login and logout, and every 5 minutes. Save this
script on your server, set the two paths, and run it from cron every minute
(needs `jq`):

```sh
#!/bin/sh
who=/path/to/Core3/MMOCoreORB/bin/log/who.json
out=/var/www/html/status.json
# Core3 refreshes who.json every 5 minutes; if it's older, the server is down.
if [ -n "$(find "$who" -mmin -10 2>/dev/null)" ]; then
  jq -c '{online: .countPlayers, accounts: .countAccounts, characters: .countPlayers}' "$who" > "$out.tmp" && mv "$out.tmp" "$out"
else
  rm -f "$out"
fi
```

Then submit the https address of `status.json`.

> **Never publish `who.json` itself.** It contains your players' IP
> addresses, account IDs and in-game locations. The script copies only the
> two totals.

If you raised `OnlineLogSeconds` in your Core3 config, raise the `10`
(minutes) to at least twice that. If your version of Core3 doesn't write
`who.json`, use the port.

### Everyone else (SWG Source, Holocore, custom)

Publish a small JSON file over https that your server or a cron job keeps
current:

```json
{ "online": 440, "accounts": 186, "characters": 440 }
```

Put `accounts` and `characters` at the top level. The SWG Unified
Launchpad shows the same accounts and characters on your server card. Keep
sending `online` too: launcher v1.0.0 reads only that.

If you only send `online`, we can't tell which one it is, so it's marked as
unstated. In that case `peak` is optional and shown beside it. XML with a
`<connected>` or `<online>` element also works.

Rules: https only (or a host:port for SWGEmu), a public address, and an
answer within 10 seconds.

## 2. Submit it on Reddit

> **Not open yet.** The form goes live on r/swg once Reddit
> finishes approving the app. You can set up your status address now.

1. Go to r/swg.
2. Open the subreddit menu (the `...` button near the community name; in
   the Reddit app, the `...` in the top bar).
3. Choose **Add your server to the population tracker** and fill in the form. Pick your server type:
   **Core3** (SWGEmu-based), **Source** (built on the original SOE source),
   **Holocore**, or **Other**; it's shown in its own column.

Within 15 minutes we test your status address and send you a Reddit message:
either your current count (accounts, if you report them), or what went wrong. Fix the problem and we
message you again as soon as it works; no need to resubmit.

A moderator then approves it and your server appears in the sidebar on the
next refresh (every 15 minutes).

## Changing or removing a listing

Submit the form again with the same server name to change your details;
the listing goes back to review until a moderator approves the change. To
remove it, message the r/swg moderators.

## What gets shown

Server name (linked to your website), server type, accounts online and
characters online. Servers that don't report accounts show characters and
peak in their own table. If your status address stops answering, your server
moves to "No response" until it's back.

We never estimate accounts from characters. Numbers are labeled as
self-reported, and accounts aren't the same as people: one person can have
more than one. Servers in the Unified Launchpad registry without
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
way, including your status address, so the launcher and the
sidebar read the same source.
