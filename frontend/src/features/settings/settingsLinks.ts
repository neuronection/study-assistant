/** Parse a location search string into the plain object TanStack Router accepts. */
export function searchObjectFromQuery(query: string): Record<string, string> {
  const result: Record<string, string> = {}
  const raw = query.startsWith('?') ? query.slice(1) : query
  if (raw === '') return result
  const params = new URLSearchParams(raw)
  for (const [key, value] of params.entries()) {
    result[key] = value
  }
  return result
}

export function splitHref(href: string): {
  pathname: string
  search: Record<string, string>
} {
  const [pathname, query = ''] = href.split('?')
  return {
    pathname: pathname || '/',
    search: searchObjectFromQuery(query),
  }
}
