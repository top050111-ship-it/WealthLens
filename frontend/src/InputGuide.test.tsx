// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import InputGuide from './InputGuide'
import DemoApp from './DemoApp'
import { setLanguage } from './i18n'

afterEach(() => { cleanup(); setLanguage('ko') })

test('shows one line of guidance and optional examples, and localizes open help in place', () => {
  render(<InputGuide topic="ledger" />)
  const guide = screen.getByRole('complementary', { name: '이 화면의 입력 안내' })
  expect(within(guide).getByText(/계좌를 먼저 만들고/)).toBeTruthy()
  const details = guide.querySelector('details')!
  expect(details.open).toBe(false)
  fireEvent.click(within(guide).getByText('입력 예시와 다음 단계'))
  expect(details.open).toBe(true)
  expect(within(guide).getByText(/가상 현금 1,250,000원/)).toBeTruthy()
  act(() => setLanguage('en'))
  expect(screen.getByRole('complementary', { name: 'Guide to this page' })).toBe(guide)
  expect(within(guide).getByText(/1,250,000 KRW of fictional cash/)).toBeTruthy()
  expect(details.open).toBe(true)
})

test('replaces contextual guidance across demo tabs', () => {
  render(<DemoApp />)
  expect(screen.getByText(/가상 가구를 먼저 살펴보고/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '버킷' }))
  expect(screen.getByText(/버킷은 목적별 돈 묶음입니다/)).toBeTruthy()
  expect(screen.queryByText(/가상 가구를 먼저 살펴보고/)).toBeNull()
})
