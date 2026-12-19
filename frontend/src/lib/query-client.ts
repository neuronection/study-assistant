import { QueryClient } from '@tanstack/react-query'

/** Application-wide query cache. Auth boundaries clear it so no previous
 * account's personal AI settings (providers, models, tasks, masked keys)
 * survive logout/login or an account switch in a shared browser. */
export const queryClient = new QueryClient()

export function clearSessionQueryCache(): void {
  queryClient.clear()
}
