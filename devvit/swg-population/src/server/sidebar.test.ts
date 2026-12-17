import assert from 'node:assert/strict'
import {test} from 'node:test'
import {END, START, spliceSidebar} from './sidebar.ts'

test('replaces only the marked block', () => {
  const before = `Rules\n\n${START}\nold table\n${END}\n\nLinks`
  assert.equal(
    spliceSidebar(before, 'new table'),
    `Rules\n\n${START}\nnew table\n${END}\n\nLinks`,
  )
})

test('is stable when run twice', () => {
  const once = spliceSidebar(`${START}${END}`, 'x') ?? ''
  assert.equal(spliceSidebar(once, 'x'), once)
})

test('leaves sidebars without both markers alone', () => {
  assert.equal(spliceSidebar('Rules', 'x'), null)
  assert.equal(spliceSidebar(`Rules ${START}`, 'x'), null)
  assert.equal(spliceSidebar(`${END} Rules ${START}`, 'x'), null)
})
