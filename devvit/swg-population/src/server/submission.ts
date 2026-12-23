// Pure validation for the "Add your server" form. Everything here is
// user-supplied and ends up in the sidebar, so it is checked strictly.

export type Check = {at: string; online: number | null; peak: number | null; error: string | null}

export type Entry = {
  id: string
  name: string
  website: string
  status: string // https URL or host:port (SWGEmu status server)
  engine: Engine
  contact: string
  submittedBy: string
  submittedAt: string
  state: 'pending' | 'approved' | 'rejected'
  note?: string
  check?: Check
  launcher?: Launcher
  launcherStatus?: string // set by the GitHub Action's registry sync
}

/** Optional details that turn a sidebar entry into a launcher listing. */
export type Launcher = Partial<Record<(typeof LAUNCHER_KEYS)[number], string>>

export const LAUNCHER_KEYS = [
  'era',
  'description',
  'discord',
  'login',
  'executable',
  'patchManifest',
  'patchBase',
  'patchFormat',
  'authMode',
  'registerUrl',
  'passwordResetUrl',
  'newsUrl',
  'bannerUrl',
] as const

/** The four a new server needs before the launcher can patch and start it. */
export const LAUNCHER_REQUIRED = ['login', 'executable', 'patchManifest', 'patchBase'] as const

export const ENGINES = ['Core3', 'Source', 'Holocore', 'Other'] as const
export type Engine = (typeof ENGINES)[number]

export type Fields = Pick<Entry, 'id' | 'name' | 'website' | 'status' | 'engine' | 'contact' | 'launcher'>

const NAME_RE = /^[\p{L}\p{N} .,'&:()!+-]{2,40}$/u
const HOST_PORT_RE = /^([a-z0-9-]+(\.[a-z0-9-]+)+):(\d{1,5})$/i

const str = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')

function webUrl(v: string, allowHttp = false): URL | null {
  if (v.length > 200 || /[\s()[\]<>]/.test(v)) return null
  try {
    const u = new URL(v)
    const okScheme = u.protocol === 'https:' || (allowHttp && u.protocol === 'http:')
    return okScheme && u.hostname.includes('.') ? u : null
  } catch {
    return null
  }
}
const httpsUrl = (v: string): URL | null => webUrl(v)

function hostPort(v: string): boolean {
  const m = HOST_PORT_RE.exec(v)
  return !!m && Number(m[3]) > 0 && Number(m[3]) < 65536
}

/** Select fields arrive as string arrays. */
const pick = (v: unknown): string => (Array.isArray(v) ? str(v[0]) : str(v))

type Rule = {label: string; ok: (v: string) => boolean; hint: string}
const https = (label: string): Rule => ({label, ok: v => !!httpsUrl(v), hint: 'a full https:// address'})
const LAUNCHER_RULES: Record<(typeof LAUNCHER_KEYS)[number], Rule> = {
  era: {label: 'Era', ok: v => ['Pre-CU', 'CU', 'NGE'].includes(v), hint: 'Pre-CU, CU or NGE'},
  description: {label: 'Description', ok: v => v.length <= 300, hint: '300 characters max'},
  discord: https('Discord invite'),
  login: {label: 'Login server', ok: hostPort, hint: 'host:port, e.g. login.myserver.com:44453'},
  executable: {
    label: 'Client executable',
    ok: v => /^[\w .-]{1,60}\.exe$/i.test(v),
    hint: 'a bare file name like SWGEmu.exe',
  },
  // http tolerated for patch data: the launcher hash-checks every file.
  patchManifest: {label: 'Patch file list URL', ok: v => !!webUrl(v, true), hint: 'a full http(s):// address'},
  patchBase: {
    label: 'Patch files base URL',
    ok: v => !!webUrl(v, true) && v.endsWith('/'),
    hint: 'a full http(s):// address ending in /',
  },
  patchFormat: {label: 'Patch list format', ok: v => ['launchpad', 'required2', 'roc'].includes(v), hint: 'a listed format'},
  authMode: {label: 'Account login', ok: v => ['none', 'launcher'].includes(v), hint: 'a listed option'},
  registerUrl: https('Registration page'),
  passwordResetUrl: https('Password reset page'),
  newsUrl: https('News feed'),
  bannerUrl: https('Banner image'),
}

function parseLauncher(v: Record<string, unknown>): Launcher | {error: string} {
  const out: Launcher = {}
  for (const key of LAUNCHER_KEYS) {
    const raw = key === 'description'
      ? str(v[key]).replace(/[\u0000-\u001f]+/g, ' ')
      : pick(v[key])
    if (!raw) continue
    const rule = LAUNCHER_RULES[key]
    if (!rule.ok(raw)) return {error: `${rule.label}: must be ${rule.hint}.`}
    out[key] = raw
  }
  return out
}

export const slug = (name: string): string =>
  name.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '')

/** Returns the cleaned fields, or a message telling the submitter what to fix. */
export function parseSubmission(v: Record<string, unknown>): Fields | {error: string} {
  const name = str(v.name).replace(/\s+/g, ' ')
  const website = str(v.website)
  const status = str(v.status)
  const contact = str(v.contact).replace(/[\r\n]+/g, ' ')

  if (!NAME_RE.test(name) || !slug(name))
    return {error: 'Server name: 2-40 characters; letters, numbers, spaces and . , \' & : ( ) ! + - only.'}
  if (!httpsUrl(website)) return {error: 'Website must be a full https:// address.'}
  if (!hostPort(status) && !httpsUrl(status))
    return {error: 'Status address must be an https:// URL, or host:port for an SWGEmu status server (e.g. login.myserver.com:44455).'}
  const engine = pick(v.engine) as Engine
  if (!ENGINES.includes(engine)) return {error: 'Server type: pick Core3, Source, Holocore or Other.'}
  if (contact.length > 100) return {error: 'Contact: 100 characters max.'}
  if (v.owner !== true) return {error: 'Please confirm you run this server.'}
  const launcher = parseLauncher(v)
  if ('error' in launcher) return launcher
  return {id: slug(name), name, website, status, engine, contact, launcher}
}

/** What a new server still lacks for a launcher listing ([] when complete). */
export function launcherMissing(l: Launcher | undefined): string[] {
  return LAUNCHER_REQUIRED.filter(k => !l?.[k]).map(k => LAUNCHER_RULES[k].label)
}

/** Registrable-ish domain (last two labels), for spotting a status host that
 *  doesn't belong to the server's website. */
function baseDomain(host: string): string {
  return host.toLowerCase().split('.').slice(-2).join('.')
}

export function statusHost(status: string): string {
  return HOST_PORT_RE.exec(status)?.[1] ?? httpsUrl(status)?.hostname ?? ''
}

export function hostMismatch(e: Pick<Entry, 'website' | 'status'>): boolean {
  const site = httpsUrl(e.website)?.hostname
  return !site || baseDomain(site) !== baseDomain(statusHost(e.status))
}

/** Validate a check result coming back from the GitHub Action. */
export function parseCheck(v: unknown, at: string): Check | null {
  if (typeof v !== 'object' || v === null) return null
  const c = v as Record<string, unknown>
  const num = (x: unknown) => (Number.isSafeInteger(x) && (x as number) >= 0 ? (x as number) : null)
  return {
    at,
    online: num(c.online),
    peak: num(c.peak),
    error: typeof c.error === 'string' ? c.error.slice(0, 200) : null,
  }
}

export function describeCheck(c: Check | undefined): string {
  if (!c) return 'not tested yet'
  return c.online === null ? `failing: ${c.error ?? 'no count'}` : `OK, ${c.online} online`
}
