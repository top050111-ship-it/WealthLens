// @vitest-environment jsdom
import { render, screen, fireEvent, cleanup } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, test, vi } from 'vitest'
import MoneyInput, { formatMoney, moneyFormData } from './MoneyInput'

afterEach(cleanup)

describe('grouped money input', () => {
  test('formats full precision and sign instead of rounding', () => {
    expect(formatMoney('123456789.12345678')).toBe('123,456,789.12345678')
    expect(formatMoney('-1000000.0001')).toBe('-1,000,000.0001')
    expect(formatMoney('')).toBe('')
  })
  test('types commas immediately and keeps cents/won and blank raw in a controlled model', async () => {
    function Example() {
      const [raw, setRaw] = useState('')
      return <><label>Amount<MoneyInput value={raw} min={-100000000000} step={.0001} onValueChange={setRaw}/></label><output>{raw}</output></>
    }
    const user = userEvent.setup();render(<Example/>)
    const input = screen.getByLabelText('Amount') as HTMLInputElement
    await user.type(input, '-1234567.0045')
    expect(input.value).toBe('-1,234,567.0045')
    expect(screen.getByRole('status').textContent).toBe('-1234567.0045')
    await user.clear(input); expect(input.value).toBe(''); expect(screen.getByRole('status').textContent).toBe('')
    await user.paste('123,456.78'); expect(input.value).toBe('123,456.78')
    expect(screen.getByRole('status').textContent).toBe('123456.78')
  })
  test('keeps raw FormData and validation; ordinary fields are untouched', async () => {
    const submit=vi.fn()
    render(<form onSubmit={e=>{e.preventDefault();submit(Object.fromEntries(moneyFormData(e.currentTarget)))}}>
      <label>Won<MoneyInput name="amount" defaultValue={1234567} min={0} max={2000000} required/></label>
      <label>Other<input name="description" defaultValue="Name, text"/></label>
      <label>Year<MoneyInput grouped={false} type="number" name="year" defaultValue={2026}/></label>
      <button>Submit</button>
    </form>)
    const user=userEvent.setup(), won=screen.getByLabelText('Won') as HTMLInputElement
    expect(won.value).toBe('1,234,567')
    expect((screen.getByLabelText('Year') as HTMLInputElement).value).toBe('2026')
    await user.click(screen.getByRole('button',{name:'Submit'}))
    expect(submit).toHaveBeenCalledWith({amount:'1234567',description:'Name, text',year:'2026'})
    await user.clear(won);await user.type(won,'3000000')
    expect(won.value).toBe('3,000,000');expect(won.checkValidity()).toBe(false)
    await user.click(screen.getByRole('button',{name:'Submit'}));expect(submit).toHaveBeenCalledTimes(1)
  })
  test('external loads and unit switches update display without losing decimal precision', () => {
    const {rerender}=render(<label>Amount<MoneyInput value={123456789} onValueChange={()=>{}}/></label>)
    expect((screen.getByLabelText('Amount') as HTMLInputElement).value).toBe('123,456,789')
    rerender(<label>Amount<MoneyInput value={12345.6789} step={.0001} onValueChange={()=>{}}/></label>)
    const input=screen.getByLabelText('Amount') as HTMLInputElement
    expect(input.value).toBe('12,345.6789');expect(input.checkValidity()).toBe(true)
    fireEvent.change(input,{target:{value:'letters'}})
    expect(input.value).toBe('12,345.6789')
  })
})
