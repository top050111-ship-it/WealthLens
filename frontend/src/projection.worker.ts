import { forecast, type Plan } from './model'
import type { Investment } from './portfolio'

export type ProjectionRequest = { plans: Plan[], investment?: Investment }

self.onmessage = (event: MessageEvent<ProjectionRequest>) => {
  const { plans, investment } = event.data
  try {
    self.postMessage(plans.map(plan => forecast(plan, investment)))
  } catch {
    self.postMessage(null)
  }
}
