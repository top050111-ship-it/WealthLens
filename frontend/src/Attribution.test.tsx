// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import Attribution, { ORIGIN_MARKER } from './Attribution'
import { setLanguage } from './i18n'

afterEach(() => { cleanup(); setLanguage('ko') })

test('credits the public source and license with a stable bilingual origin marker', () => {
  render(<Attribution/>)
  const footer = screen.getByRole('contentinfo')
  expect(footer.getAttribute('data-origin')).toBe(ORIGIN_MARKER)
  expect(screen.getByText('@top050111-ship-it')).toBeTruthy()
  expect(screen.getByRole('link', { name: '원본 소스 코드' }).getAttribute('href')).toBe('https://github.com/top050111-ship-it/WealthLens')
  expect(screen.getByRole('link', { name: 'AGPL-3.0' }).getAttribute('href')).toBe('https://github.com/top050111-ship-it/WealthLens/blob/main/LICENSE')
  expect(screen.getByText('보증 없이 제공됩니다')).toBeTruthy()
  act(() => setLanguage('en'))
  expect(screen.getByRole('link', { name: 'Original source code' })).toBeTruthy()
  expect(screen.getByText('Provided without warranty')).toBeTruthy()
  expect(footer.getAttribute('data-origin')).toBe(ORIGIN_MARKER)
})
