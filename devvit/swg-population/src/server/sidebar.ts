// Old-Reddit sidebar markers. Mods paste both lines into the sidebar once;
// the app only ever rewrites what sits between them.
export const START = '[](#swg-pop-start)'
export const END = '[](#swg-pop-end)'

/** Replace the block between the markers; null when the markers are absent. */
export function spliceSidebar(sidebar: string, block: string): string | null {
  const a = sidebar.indexOf(START)
  const b = a < 0 ? -1 : sidebar.indexOf(END, a + START.length)
  if (b < 0) return null
  return `${sidebar.slice(0, a + START.length)}\n${block}\n${sidebar.slice(b)}`
}
