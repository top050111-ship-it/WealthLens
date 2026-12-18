import { forecast, type Plan } from './model'

self.onmessage = (event: MessageEvent<Plan[]>) => {
  try {
    self.postMessage(event.data.map(forecast))
  } catch {
    self.postMessage(null)
  }
}
