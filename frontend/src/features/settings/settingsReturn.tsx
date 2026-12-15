import { createContext, useContext } from 'react'

export interface SettingsReturnValue {
  /** Last non-settings location (pathname + query) observed by the app shell. */
  previousHref: string | null
}

export const SettingsReturnContext = createContext<SettingsReturnValue>({
  previousHref: null,
})

export function useSettingsReturn(): SettingsReturnValue {
  return useContext(SettingsReturnContext)
}
