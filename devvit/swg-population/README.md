# swg-population

Live player counts for SWG servers in the r/swg sidebar, with a self-serve
form for server owners.

## How it works

- **Owners** open the subreddit menu, choose **Add your server to the
  population tracker**, and enter a name, website, and status address (an
  https URL, or `host:port` for an SWGEmu status server). Owner guide:
  `docs/POPULATION_TRACKING.md` in the launcher repo.
- **Mods** get a modmail notification per submission and use **Review server
  submissions** in the subreddit menu to approve, reject, or remove. The
  review form shows each submission's latest test result and flags status
  hosts that aren't on the server's website domain.
- **A GitHub Action** in the launcher repo runs every 15 minutes. It pulls
  submissions from this app, merges them with the launcher registry, tests
  every status address, renders the table, and pushes it back with the test
  results.
- **Launcher listing (optional):** owners can also fill in login, client,
  and patch details plus links. For approved submissions the Action opens
  one pull request per server (`reddit/<serverId>` branch) that adds or
  updates its registry manifest; merging it puts the server, or its new
  details, in the launcher. Re-runs never open duplicate PRs, and a closed
  PR stays closed until the owner submits different details. The owner is
  messaged at each step (waiting for review, listed, declined, or what's
  missing).
- **This app** writes the table to:
  - a **"Live Server Population"** text widget (new Reddit and apps); created on first run
  - the **old-Reddit sidebar**, between `[](#swg-pop-start)` and `[](#swg-pop-end)`, only if a mod placed those markers
  - the wiki page **`/wiki/population`**; created on first run

  and messages a pending submitter whenever their status address starts or
  stops working, so they know whether to fix it before review.

The app makes no outbound requests. Submissions live in the app's Redis.
Limits: 3 servers per account; a server name already submitted by another
account can't be taken over (mods handle disputes).

## External endpoints

Both are global scope and require a managed token in the `Authorization`
header. The only caller is the launcher repo's GitHub Action.

- `POST /external/servers`: returns non-rejected submissions
  (`id, name, website, status, state`).
- `POST /external/population`: body `{"markdown": "...", "checks": {"<id>":
  {"online", "peak", "error"}}}`. Markdown at most 9,000 characters.

## Setup

1. **Request external endpoint access.** It's a limited-access Devvit
   feature; apply through the form on the "External Endpoints" docs page.
2. `npm install`, then `npx devvit login` and `npm run upload`.
3. Install the app on r/swg. Run `npx devvit logs r/swg` and copy the
   `DEVVIT_ENDPOINT: ...` line printed on install (the `/external/` base URL).
4. In the app's Developer Settings, create an App Token. Copy the secret
   (shown once).
5. In the GitHub repo, under Settings > Actions > General, allow GitHub
   Actions to create pull requests. Then add two Actions secrets: `DEVVIT_ENDPOINT` (step 3)
   and `DEVVIT_TOKEN` (step 4).
6. Run the workflow once by hand (Actions tab, "Push population to r/swg",
   "Run workflow") and check the sidebar.
7. Optional, old Reddit: paste these two lines into the sidebar where the
   table should go:

   ```
   [](#swg-pop-start)
   [](#swg-pop-end)
   ```

## Development

`npm test` typechecks and runs the unit tests. `npm run playtest` on a test
subreddit to try the forms.
