import { createContext, useContext, useEffect } from 'react'

export const sessionExpiredEvent = 'wealthlens:session-expired'
let epoch = 0
export const sessionEpoch = () => epoch
export const sessionStarted = () => { epoch++ }
export function sessionExpired(startedAt = epoch) { if (startedAt === epoch) window.dispatchEvent(new Event(sessionExpiredEvent)) }

type Status = { dirty: boolean, busy: boolean }
export const HostedState = createContext<{
  report: (pane: string, status: Status) => void
  notify: (message: string) => void
} | null>(null)

export function useHostedStatus(pane: string, dirty: boolean, busy: boolean) {
  const shell = useContext(HostedState)
  useEffect(() => { shell?.report(pane, { dirty, busy }) }, [shell?.report, pane, dirty, busy])
  useEffect(() => () => shell?.report(pane, { dirty: false, busy: false }), [shell?.report, pane])
  return shell?.notify
}
