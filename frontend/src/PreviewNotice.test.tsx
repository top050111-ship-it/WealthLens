// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import PreviewNotice from './PreviewNotice'
import { setLanguage } from './i18n'
afterEach(() => { cleanup(); setLanguage('ko') })
test('a persistent preview warning is clear in both languages', () => {
  render(<PreviewNotice/>)
  expect(screen.getByText('가상 데이터 전용 테스트')).toBeTruthy()
  expect(screen.getByText(/실제 재무 자료/)).toBeTruthy()
  act(() => setLanguage('en'))
  expect(screen.getByText('Synthetic-data preview only')).toBeTruthy()
})
