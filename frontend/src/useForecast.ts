import { useEffect, useState } from 'react'
import type { Forecast, Plan } from './model'
import type { Investment } from './portfolio'
import type { ProjectionRequest } from './projection.worker'

export function useForecast(plans: Plan[], investment?: Investment) {
  const [result, setResult] = useState<ProjectionRequest & { data: Forecast[] | null }>()
  useEffect(() => {
    const worker = new Worker(new URL('./projection.worker.ts', import.meta.url), { type: 'module' })
    worker.onmessage = event => setResult({ plans, investment, data: event.data })
    worker.onerror = () => setResult({ plans, investment, data: null })
    const timer = setTimeout(() => worker.postMessage({ plans, investment } satisfies ProjectionRequest), 100)
    return () => {
      clearTimeout(timer)
      worker.terminate()
    }
  }, [plans, investment])
  const current = result?.investment === investment ? result : undefined
  return { data: current?.data, computed: current?.plans, pending: current?.plans !== plans }
}
