import {once} from 'node:events'
import type {IncomingMessage, ServerResponse} from 'node:http'
import {
  context,
  createServer,
  externalEndpoints,
  getServerPort,
  reddit,
  redis,
} from '@devvit/web/server'
import type {Form, UiResponse} from '@devvit/web/shared'
import {spliceSidebar} from './sidebar.ts'
import {
  describeCheck,
  type Entry,
  hostMismatch,
  LAUNCHER_KEYS,
  launcherMissing,
  parseCheck,
  parseSubmission,
} from './submission.ts'

const WIDGET_NAME = 'Live Server Population'
const WIKI_PAGE = 'population'
const REASON = 'Live server population'
const MAX_LEN = 9000 // ponytail: room under old Reddit's 10,240-char sidebar cap
const MAX_PER_USER = 3
const KEY = 'servers' // Redis hash: entry id -> Entry JSON
const GUIDE =
  'https://github.com/srwim/SWG-Unified-Launchpad/blob/main/docs/POPULATION_TRACKING.md'

type Handler = (body: Record<string, unknown>) => Promise<[number, object]>
const ok = (json: object): [number, object] => [200, json]

const routes: Record<string, Handler> = {
  '/internal/menu/submit': async () => ok(await submitMenu()),
  '/internal/form/submit': async b => ok(await submitForm(b)),
  '/internal/menu/review': async () => ok(await reviewMenu()),
  '/internal/form/review': async b => ok(await reviewForm(b)),
  '/internal/on/app/install': async () => ok(await onInstall()),
  '/external/servers': async () => ok(await listServers()),
  '/external/population': onPopulation,
}

createServer(async (req, rsp) => {
  try {
    const route = req.method === 'POST' ? routes[req.url?.split('?')[0] ?? ''] : undefined
    if (!route) return send(rsp, 404, {error: 'not found'})
    send(rsp, ...(await route(await readJson(req))))
  } catch (err) {
    console.error(err)
    send(rsp, 500, {error: String(err)})
  }
}).listen(getServerPort())

// ---------- storage ----------

async function allEntries(): Promise<Entry[]> {
  return Object.values(await redis.hGetAll(KEY)).map(v => JSON.parse(v) as Entry)
}

async function getEntry(id: string): Promise<Entry | undefined> {
  const v = await redis.hGet(KEY, id)
  return v ? (JSON.parse(v) as Entry) : undefined
}

async function saveEntry(e: Entry): Promise<void> {
  await redis.hSet(KEY, {[e.id]: JSON.stringify(e)})
}

// ---------- owner: "Add your server" ----------

const SUBMIT_FORM: Form = {
  title: 'Add your server to the population tracker',
  description:
    'Your live player count appears in the r/swg sidebar once a moderator approves it. ' +
    'Add the optional launcher details to be listed in the SWG Unified Launchpad too. ' +
    `We test your status address every 15 minutes and message you the result. Setup help: ${GUIDE}`,
  acceptLabel: 'Submit',
  fields: [
    {type: 'string', name: 'name', label: 'Server name', required: true},
    {type: 'string', name: 'website', label: 'Website', placeholder: 'https://myserver.com', required: true},
    {
      type: 'string',
      name: 'status',
      label: 'Status address',
      placeholder: 'login.myserver.com:44455  or  https://myserver.com/status.json',
      helpText:
        'SWGEmu servers: your login host and status port (default 44455). ' +
        'Others: an https URL returning JSON like {"online": 142}.',
      required: true,
    },
    {
      type: 'select',
      name: 'engine',
      label: 'Server type',
      required: true,
      options: [
        {label: 'Core3 (SWGEmu-based)', value: 'Core3'},
        {label: 'Source (based on the original SOE source)', value: 'Source'},
        {label: 'Holocore (ProjectSWG)', value: 'Holocore'},
        {label: 'Other', value: 'Other'},
      ],
    },
    {type: 'string', name: 'contact', label: 'Your contact for the mods (optional)', placeholder: 'Discord handle'},
    {
      type: 'group',
      label: 'Launcher listing (optional)',
      helpText:
        'Fill these to appear in the SWG Unified Launchpad, which patches and starts your client. ' +
        'New servers need the first four.',
      fields: [
        {type: 'string', name: 'login', label: 'Login server', placeholder: 'login.myserver.com:44453'},
        {type: 'string', name: 'executable', label: 'Client executable', placeholder: 'SWGEmu.exe'},
        {
          type: 'string',
          name: 'patchManifest',
          label: 'Patch file list URL',
          placeholder: 'https://patch.myserver.com/files.json',
          helpText: 'The list your current launcher downloads: files.json, required2.txt or a ROC list.',
        },
        {type: 'string', name: 'patchBase', label: 'Patch files base URL', placeholder: 'https://patch.myserver.com/files/'},
        {
          type: 'select',
          name: 'patchFormat',
          label: 'Patch list format',
          options: [
            {label: 'Launchpad files.json (sha256 list)', value: 'launchpad'},
            {label: 'required2.txt (Launchpad 2 / SWGEmu)', value: 'required2'},
            {label: 'ROC launcher list', value: 'roc'},
          ],
        },
        {
          type: 'select',
          name: 'authMode',
          label: 'Account login',
          options: [
            {label: 'Players log in at the in-game screen', value: 'none'},
            {label: 'The launcher asks for username and password', value: 'launcher'},
          ],
        },
      ],
    },
    {
      type: 'group',
      label: 'Links and details (optional)',
      helpText: 'Shown on your server card in the launcher.',
      fields: [
        {
          type: 'select',
          name: 'era',
          label: 'Era',
          options: ['Pre-CU', 'CU', 'NGE'].map(e => ({label: e, value: e})),
        },
        {type: 'paragraph', name: 'description', label: 'Short description (300 characters max)'},
        {type: 'string', name: 'discord', label: 'Discord invite', placeholder: 'https://discord.gg/...'},
        {type: 'string', name: 'registerUrl', label: 'Account registration page'},
        {type: 'string', name: 'passwordResetUrl', label: 'Password reset page'},
        {type: 'string', name: 'newsUrl', label: 'News feed (RSS or Atom)'},
        {type: 'image', name: 'bannerUrl', label: 'Banner image'},
      ],
    },
    {type: 'boolean', name: 'owner', label: 'I run this server or have permission to list it'},
  ],
}

const SELECTS = new Set(['engine', 'patchFormat', 'authMode', 'era'])

/** Form values for re-opening the form: selects take arrays. */
function formData(v: Record<string, unknown>): Record<string, string | string[] | boolean> {
  const out: Record<string, string | string[] | boolean> = {}
  for (const [k, x] of Object.entries(v)) {
    if (typeof x === 'boolean') out[k] = x
    else if (Array.isArray(x)) out[k] = x.map(String)
    else if (typeof x === 'string') out[k] = SELECTS.has(k) ? [x] : x
  }
  return out
}

async function submitMenu(): Promise<UiResponse> {
  const user = context.username
  if (!user) return {showToast: 'Log in to add a server.'}
  const mine = (await allEntries())
    .filter(e => e.submittedBy === user)
    .sort((a, b) => b.submittedAt.localeCompare(a.submittedAt))[0]
  const data = mine && formData({
    name: mine.name,
    website: mine.website,
    status: mine.status,
    engine: mine.engine,
    contact: mine.contact,
    ...mine.launcher,
  })
  return {showForm: {name: 'submitServer', form: SUBMIT_FORM, data}}
}

async function submitForm(v: Record<string, unknown>): Promise<UiResponse> {
  const user = context.username
  if (!user) return {showToast: 'Log in to add a server.'}
  const fields = parseSubmission(v)
  if ('error' in fields) {
    // Re-open the form with their input so nothing is lost.
    const form = {...SUBMIT_FORM, description: `⚠ ${fields.error}`}
    return {showForm: {name: 'submitServer', form, data: formData(v)}}
  }

  const entries = await allEntries()
  const existing = entries.find(e => e.id === fields.id)
  if (existing && existing.submittedBy !== user)
    return {showToast: `"${fields.name}" is already submitted by another account. Message the r/swg mods to change it.`}
  if (!existing && entries.filter(e => e.submittedBy === user).length >= MAX_PER_USER)
    return {showToast: `Limit is ${MAX_PER_USER} servers per account; message the mods for more.`}

  // ponytail: an edit goes back to pending (off the sidebar) until re-approved.
  // Keep the approved copy live during review if owners edit often.
  await saveEntry({...fields, submittedBy: user, submittedAt: new Date().toISOString(), state: 'pending'})
  await notifyMods(
    `Server submission: ${fields.name}`,
    `u/${user} ${existing ? 'updated' : 'submitted'} **${fields.name}**.\n\n${details({...fields, submittedBy: user})}\n\n` +
      'The status address is tested within 15 minutes. Review it from the subreddit menu: "Review server submissions".',
  )
  return {
    showToast: {
      text: 'Submitted. We test your status address within 15 minutes and message you the result.',
      appearance: 'success',
    },
  }
}

// ---------- moderators: review ----------

const ACTIONS = [
  {label: 'Approve: show in sidebar', value: 'approve'},
  {label: 'Reject: hide, tell the submitter', value: 'reject'},
  {label: 'Remove: delete entirely', value: 'remove'},
]

async function reviewMenu(): Promise<UiResponse> {
  const entries = (await allEntries())
    .filter(e => e.state !== 'rejected')
    .sort((a, b) => Number(a.state !== 'pending') - Number(b.state !== 'pending') || a.name.localeCompare(b.name))
  if (!entries.length) return {showToast: 'No server submissions yet.'}
  const pending = entries.filter(e => e.state === 'pending')
  return {
    showForm: {
      name: 'reviewServer',
      form: {
        title: `Server submissions (${pending.length} pending)`,
        description: pending.map(e => `${e.name}\n${details(e)}`).join('\n\n') || 'Nothing pending.',
        acceptLabel: 'Apply',
        fields: [
          {
            type: 'select',
            name: 'id',
            label: 'Server',
            required: true,
            options: entries.map(e => ({
              label: `${e.name} [${e.state}] ${describeCheck(e.check)}`.slice(0, 100),
              value: e.id,
            })),
          },
          {type: 'select', name: 'action', label: 'Action', required: true, options: ACTIONS},
          {type: 'paragraph', name: 'note', label: 'Note to the submitter (optional)'},
        ],
      },
    },
  }
}

async function reviewForm(v: Record<string, unknown>): Promise<UiResponse> {
  if (!(await isMod())) return {showToast: 'Moderators only.'}
  const first = (x: unknown) => (Array.isArray(x) ? String(x[0] ?? '') : String(x ?? ''))
  const id = first(v.id)
  const action = first(v.action)
  const note = typeof v.note === 'string' ? v.note.trim().slice(0, 500) : ''
  const e = await getEntry(id)
  if (!e) return {showToast: 'That submission no longer exists.'}

  if (action === 'remove') await redis.hDel(KEY, [id])
  else if (action === 'approve' || action === 'reject') {
    e.state = action === 'approve' ? 'approved' : 'rejected'
    if (note) e.note = note
    await saveEntry(e)
  } else return {showToast: 'Pick an action.'}

  const verdict = {
    approve: 'is approved; it appears in the r/swg sidebar on the next refresh (within 15 minutes).',
    reject: 'was not approved.',
    remove: 'was removed from the population tracker.',
  }[action]
  await dm(e.submittedBy, `r/swg population tracker: ${e.name}`,
    `**${e.name}** ${verdict}${note ? `\n\nModerator note: ${note}` : ''}`)
  const done = {approve: 'approved', reject: 'rejected', remove: 'removed'}[action]
  return {showToast: {text: `${e.name}: ${done}.`, appearance: 'success'}}
}

async function isMod(): Promise<boolean> {
  const {username, subredditName} = context
  if (!username || !subredditName) return false
  const mods = await reddit.getModerators({subredditName, username}).all()
  return mods.some(m => m.username.toLowerCase() === username.toLowerCase())
}

// ---------- GitHub Action endpoints (managed token; Devvit checks it) ----------

async function listServers(): Promise<object> {
  const servers = (await allEntries())
    .filter(e => e.state !== 'rejected')
    .map(({id, name, website, status, engine, state, launcher}) => ({id, name, website, status, engine, state, launcher}))
  return {servers}
}

async function onPopulation(body: Record<string, unknown>): Promise<[number, object]> {
  const md = body.markdown
  if (typeof md !== 'string' || !md.trim() || md.length > MAX_LEN)
    return [400, {error: `markdown must be a non-empty string under ${MAX_LEN} chars`}]
  const sub = context.subredditName
  if (!sub) throw Error('no subreddit context')

  const results = await Promise.allSettled([
    upsertWidget(sub, md),
    updateOldSidebar(sub, md),
    updateWiki(sub, md),
    recordChecks(body.checks),
  ])
  const failed = results.flatMap((r, i) =>
    r.status === 'rejected' ? [`${['widget', 'sidebar', 'wiki', 'checks'][i]}: ${r.reason}`] : [],
  )
  failed.forEach(f => console.error(f))
  return failed.length ? [502, {status: 'partial', failed}] : [200, {status: 'ok'}]
}

/** Store each test result; message a pending submitter whenever their
 *  endpoint starts or stops working, so they know whether to fix it. */
async function recordChecks(checks: unknown): Promise<void> {
  if (typeof checks !== 'object' || checks === null) return
  const at = new Date().toISOString()
  for (const [id, raw] of Object.entries(checks)) {
    const e = await getEntry(id)
    const check = parseCheck(raw, at)
    if (!e || !check) continue
    const wasOk = e.check ? e.check.online !== null : undefined
    const isOk = check.online !== null
    e.check = check
    const launcherStatus = (raw as {launcher?: unknown}).launcher
    const launcherChanged =
      e.state === 'approved' && typeof launcherStatus === 'string' && launcherStatus !== e.launcherStatus
    if (launcherChanged) e.launcherStatus = launcherStatus.slice(0, 300)
    await saveEntry(e)
    if (launcherChanged)
      await dm(e.submittedBy, `r/swg launcher listing: ${e.name}`,
        `SWG Unified Launchpad status for **${e.name}**: ${e.launcherStatus}\n\n` +
          'Submit the r/swg form again to add or change launcher details.')
    if (e.state !== 'pending' || wasOk === isOk) continue
    await dm(e.submittedBy, `r/swg population tracker: ${e.name}`,
      isOk
        ? `Your status address works: **${check.online} online**${check.peak !== null ? `, peak ${check.peak}` : ''}. ` +
            'A moderator will review it shortly.'
        : `We couldn't read a player count from \`${e.status}\`: ${check.error ?? 'unknown error'}.\n\n` +
            `We retry every 15 minutes and will message you when it works. Setup help: ${GUIDE}`)
  }
}

// ---------- sidebar / wiki ----------

async function upsertWidget(sub: string, text: string): Promise<void> {
  const existing = (await reddit.getWidgets(sub)).find(w => w.name === WIDGET_NAME)
  const data = {type: 'textarea' as const, subreddit: sub, shortName: WIDGET_NAME, text}
  if (existing) await reddit.updateWidget({...data, id: existing.id})
  else await reddit.addWidget(data)
}

async function updateOldSidebar(sub: string, md: string): Promise<void> {
  const page = await reddit.getWikiPage(sub, 'config/sidebar')
  const next = spliceSidebar(page.content, md)
  if (next !== null && next !== page.content) await page.update(next, REASON)
}

async function updateWiki(sub: string, content: string): Promise<void> {
  const opts = {subredditName: sub, page: WIKI_PAGE, content, reason: REASON}
  try {
    await reddit.updateWikiPage(opts)
  } catch {
    await reddit.createWikiPage(opts) // first run: page doesn't exist yet
  }
}

// ---------- helpers ----------

type Detail = Pick<Entry, 'website' | 'status' | 'engine' | 'contact' | 'submittedBy'> &
  Partial<Pick<Entry, 'check' | 'launcher' | 'launcherStatus'>>

function details(e: Detail): string {
  const given = LAUNCHER_KEYS.filter(k => e.launcher?.[k])
  const missing = launcherMissing(e.launcher)
  return [
    `Website: ${e.website}`,
    `Type: ${e.engine}`,
    `Status: ${e.status}${hostMismatch(e) ? ' (⚠ not on the website\'s domain; verify ownership)' : ''}`,
    `Contact: ${e.contact || 'none'} (u/${e.submittedBy})`,
    `Last test: ${describeCheck(e.check)}`,
    `Launcher fields: ${given.length ? given.join(', ') : 'none'}` +
      (missing.length && given.length ? ` (new servers also need: ${missing.join(', ')})` : ''),
    ...(e.launcher?.patchManifest ? [`Patch list: ${e.launcher.patchManifest}`] : []),
    ...(e.launcherStatus ? [`Launcher: ${e.launcherStatus}`] : []),
  ].join('\n\n')
}

async function notifyMods(subject: string, bodyMarkdown: string): Promise<void> {
  try {
    await reddit.modMail.createModNotification({subject, bodyMarkdown, subredditId: context.subredditId})
  } catch (err) {
    console.error('modmail failed', err) // never block a submission on this
  }
}

async function dm(to: string, subject: string, text: string): Promise<void> {
  try {
    await reddit.sendPrivateMessage({to, subject, text})
  } catch (err) {
    console.error(`message to u/${to} failed`, err)
  }
}

// Logs the base URL the GitHub Action needs (`npx devvit logs <sub>`).
async function onInstall(): Promise<object> {
  const {appSlug, subredditId} = context
  if (!appSlug || !subredditId) return {}
  try {
    console.log(`DEVVIT_ENDPOINT: ${await externalEndpoints.getExternalUrl({appSlug, locationId: subredditId})}`)
  } catch (err) {
    // Before Reddit grants external endpoint access this is refused; the
    // install must still succeed so the forms can be used and tested.
    console.log(`DEVVIT_ENDPOINT not available yet (${err}); reinstall after access is granted`)
  }
  return {}
}

async function readJson(req: IncomingMessage): Promise<Record<string, unknown>> {
  const chunks: Buffer[] = []
  req.on('data', c => chunks.push(c))
  await once(req, 'end')
  const v: unknown = JSON.parse(Buffer.concat(chunks).toString() || '{}')
  return typeof v === 'object' && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {}
}

function send(rsp: ServerResponse, status: number, json: object): void {
  const body = JSON.stringify(json)
  rsp.writeHead(status, {'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body)})
  rsp.end(body)
}
