import { useEffect, useState } from 'react'
import type { Forecast, Plan } from './model'

export function useForecast(plans: Plan[]) {
  const [result, setResult] = useState<{ plans: Plan[], data: Forecast[] | null }>()
  useEffect(() => {
    const worker = new Worker(new URL('./projection.worker.ts', import.meta.url), { type: 'module' })
    worker.onmessage = event => setResult({ plans, data: event.data })
    worker.onerror = () => setResult({ plans, data: null })
    const timer = setTimeout(() => worker.postMessage(plans), 100)
    return () => {
      clearTimeout(timer)
      worker.terminate()
    }
  }, [plans])
  return { data: result?.data, computed: result?.plans, pending: result?.plans !== plans }
}
