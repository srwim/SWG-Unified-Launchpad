import assert from 'node:assert/strict'
import {test} from 'node:test'
import {hostMismatch, launcherMissing, parseCheck, parseSubmission, slug} from './submission.ts'

const good = {
  name: '  SWG  Example (EU) ',
  website: 'https://swgexample.com',
  status: 'https://swgexample.com/status.json',
  engine: ['Core3'],
  contact: 'discord.gg/abc',
  owner: true,
}

test('accepts a clean submission and normalizes it', () => {
  assert.deepEqual(parseSubmission(good), {
    id: 'swg-example-eu',
    name: 'SWG Example (EU)',
    website: 'https://swgexample.com',
    status: 'https://swgexample.com/status.json',
    engine: 'Core3',
    contact: 'discord.gg/abc',
    launcher: {},
  })
})

test('keeps valid launcher fields, unwrapping selects', () => {
  const r = parseSubmission({
    ...good,
    login: 'login.swgexample.com:44453',
    executable: 'SWGEmu.exe',
    patchManifest: 'http://patch.swgexample.com/required2.txt',
    patchBase: 'http://patch.swgexample.com/',
    patchFormat: ['required2'],
    era: ['Pre-CU'],
    description: 'Line one\nline two',
    bannerUrl: '',
  })
  assert.ok(!('error' in r))
  assert.deepEqual(r.launcher, {
    era: 'Pre-CU',
    description: 'Line one line two',
    login: 'login.swgexample.com:44453',
    executable: 'SWGEmu.exe',
    patchManifest: 'http://patch.swgexample.com/required2.txt',
    patchBase: 'http://patch.swgexample.com/',
    patchFormat: 'required2',
  })
  assert.deepEqual(launcherMissing(r.launcher), [])
  assert.deepEqual(launcherMissing({login: 'a.b:1'}), [
    'Client executable',
    'Patch file list URL',
    'Patch files base URL',
  ])
})

test('rejects unsafe launcher fields', () => {
  const bad: Record<string, unknown>[] = [
    {executable: '..\\evil.exe'},
    {executable: 'C:/x/SWGEmu.exe'},
    {executable: 'payload.bat'},
    {patchBase: 'https://patch.swgexample.com/files'},
    {patchManifest: 'file:///C:/x.json'},
    {login: 'login.swgexample.com'},
    {discord: 'http://discord.gg/x'},
    {era: ['Classic']},
    {patchFormat: ['swglegends']},
    {description: 'x'.repeat(301)},
  ]
  for (const b of bad) assert.ok('error' in parseSubmission({...good, ...b}), JSON.stringify(b))
})

test('accepts an SWGEmu host:port', () => {
  const r = parseSubmission({...good, status: 'login.swgexample.com:44455'})
  assert.ok(!('error' in r))
})

test('rejects markdown and bad addresses', () => {
  const bad: Record<string, unknown>[] = [
    {name: '[Click](https://x.y)'},
    {name: 'a|b'},
    {name: 'x'},
    {website: 'http://swgexample.com'},
    {website: 'https://swgexample.com/a)(b'},
    {status: 'swgexample.com'},
    {status: 'login.swgexample.com:70000'},
    {status: 'ftp://swgexample.com'},
    {owner: false},
    {engine: ['NGE']},
    {engine: undefined},
    {contact: 'x'.repeat(101)},
  ]
  for (const b of bad) assert.ok('error' in parseSubmission({...good, ...b}), JSON.stringify(b))
})

test('slug is stable for the duplicate check', () => {
  assert.equal(slug('SWG: Example!'), slug('swg example'))
})

test('flags a status host on another domain', () => {
  assert.equal(hostMismatch({website: 'https://www.swgr.org', status: 'login.swgr.org:44455'}), false)
  assert.equal(hostMismatch({website: 'https://swgr.org', status: 'https://evil.example/s.json'}), true)
})

test('check results are clamped to sane values', () => {
  assert.deepEqual(parseCheck({online: 5, peak: -1, error: 'x'.repeat(300)}, 't'), {
    at: 't',
    online: 5,
    peak: null,
    error: 'x'.repeat(200),
  })
  assert.equal(parseCheck('nope', 't'), null)
})
