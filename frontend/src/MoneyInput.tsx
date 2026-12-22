import { useLayoutEffect, useRef, useState, type InputHTMLAttributes } from 'react'
import { language } from './i18n'

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'defaultValue' | 'onChange'> & {
  value?: string | number
  defaultValue?: string | number
  grouped?: boolean
  onValueChange?: (raw: string) => void
}
export const rawMoney = (value: string) => value.replace(/,/g, '')
export function formatMoney(value: string | number): string {
  const raw = rawMoney(String(value))
  const [whole, fraction] = raw.split('.')
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction === undefined ? '' : '.' + fraction)
}
const partial = /^-?\d*(?:\.\d*)?$/
const complete = /^-?(?:\d+(?:\.\d*)?|\.\d+)$/
const sameNumber = (a: string, b: string) => a === b || (complete.test(a) && complete.test(b) && Number(a) === Number(b))

/** Keep grouping a display concern; the original numeric string is supplied to state and form payloads. */
export default function MoneyInput({ grouped = true, ...props }: Props) {
  if (!grouped) {
    const { onValueChange, ...native } = props
    return <input {...native} onChange={onValueChange && (event => onValueChange(event.target.value))} />
  }
  return <GroupedMoneyInput {...props}/>
}

function GroupedMoneyInput({ value, defaultValue, onValueChange, type: _type = 'number', inputMode, min, max, step, onBlur, ...props }: Props) {
  const controlled = value !== undefined
  const [draft, setDraft] = useState(() => rawMoney(String(value ?? defaultValue ?? '')))
  const ref = useRef<HTMLInputElement>(null)
  const caret = useRef<number | null>(null)
  const lastEmission = useRef<string | null>(null)
  // Sync externally loaded values and unit changes, but preserve trailing decimal/zeros while editing.
  useLayoutEffect(() => {
    if (!controlled) return
    const next = rawMoney(String(value ?? ''))
    setDraft(old => sameNumber(old, next) || (lastEmission.current === old && old === '' && next === '0') ? old : next)
  }, [controlled, value])
  const display = formatMoney(draft)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const n = Number(draft)
    const stride = step === 'any' ? 0 : Number(step ?? (_type === 'text' ? 'any' : 1))
    const ratio = (n - (min === undefined ? 0 : Number(min))) / stride
    const invalid = draft !== '' && (!complete.test(draft) || !Number.isFinite(n) ||
      (min !== undefined && n < Number(min)) || (max !== undefined && n > Number(max)) ||
      (stride > 0 && Math.abs(ratio - Math.round(ratio)) > Math.min(0.01, Math.max(1e-7, Math.abs(ratio) * Number.EPSILON * 4))))
    el.setCustomValidity(invalid ? (language() === 'en' ? 'Enter a valid amount within the allowed range.' : '허용 범위에 맞는 금액을 입력하세요.') : '')
    if (caret.current !== null) {
      let i = 0, count = 0
      while (i < display.length && count < caret.current) { if (display[i] !== ',') count++; i++ }
      if (document.activeElement === el) el.setSelectionRange(i, i)
      caret.current = null
    }
  }, [display, draft, min, max, step, _type])
  // Native reset restores the uncontrolled default without changing state/model.
  useLayoutEffect(() => {
    const form = ref.current?.form
    if (!form || controlled) return
    const reset = () => { lastEmission.current = null; setDraft(rawMoney(String(defaultValue ?? ''))) }
    form.addEventListener('reset', reset)
    return () => form.removeEventListener('reset', reset)
  }, [controlled, defaultValue])
  return <input {...props} ref={ref} type="text" min={min} max={max} step={step} data-money-input="true"
    inputMode={inputMode ?? (Number(min) < 0 || (step !== undefined && step !== 1 && step !== '1') ? 'decimal' : 'numeric')}
    value={display}
    onChange={event => {
      const text = event.target.value
      const incoming = rawMoney(text.trim())
      if (!partial.test(incoming)) return
      caret.current = rawMoney(text.slice(0, event.target.selectionStart ?? text.length)).length
      setDraft(incoming)
      if (incoming === '' || complete.test(incoming)) {
        lastEmission.current = incoming
        onValueChange?.(incoming)
      }
    }}
    onBlur={event => { if (controlled && (draft === '' ? value === 0 : !complete.test(draft))) setDraft(rawMoney(String(value ?? ''))); onBlur?.(event) }}
  />
}

/** FormData callers keep raw, ungrouped strings for explicitly marked money inputs only. */
export function moneyFormData(form: HTMLFormElement): FormData {
  const values = new FormData(form)
  form.querySelectorAll<HTMLInputElement>('input[data-money-input][name]').forEach(input => {
    if (input.name && !input.matches(':disabled')) values.set(input.name, rawMoney(input.value))
  })
  return values
}
