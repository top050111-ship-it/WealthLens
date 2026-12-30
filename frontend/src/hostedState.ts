import { createContext, useContext, useEffect } from 'react'

export const sessionExpiredEvent = 'wealthlens:session-expired'
let epoch = 0
let owner: string | undefined
let sessionChannel: BroadcastChannel | undefined
export const sessionEpoch = () => epoch
export const sessionOwner = () => owner
export function sessionStarted(nextOwner?: string) { epoch++; owner = nextOwner }
export function sessionExpired(startedAt = epoch) {
  if (startedAt === epoch) {
    epoch++
    window.dispatchEvent(new Event(sessionExpiredEvent))
  }
}

// Same-origin browser tabs share the server cookie. Promptly lock other tabs
// when this page changes it. The server owner check is the mandatory boundary;
// BroadcastChannel is only a convenience (it may be unavailable or delayed).
export function watchSessionChanges() {
  if (typeof window.BroadcastChannel !== 'function') return () => {}
  let channel: BroadcastChannel
  try { channel = new window.BroadcastChannel('wealthlens:session-changed') } catch { return () => {} }
  sessionChannel = channel
  channel.onmessage = () => sessionExpired()
  return () => { channel.close(); if (sessionChannel === channel) sessionChannel = undefined }
}
export function notifySessionChanged() {
  try { sessionChannel?.postMessage('changed') } catch { /* owner binding remains enforced by the API */ }
}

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
