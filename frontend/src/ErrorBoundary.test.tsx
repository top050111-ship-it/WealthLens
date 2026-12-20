// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import ErrorBoundary from './ErrorBoundary'
afterEach(() => { cleanup(); vi.restoreAllMocks() })
test('render errors have a recovery screen without displaying error values', () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  function Broken(): never { throw new Error('synthetic-private-render-value') }
  render(<ErrorBoundary><Broken /></ErrorBoundary>)
  expect(screen.getByRole('button', { name: '화면 다시 불러오기' })).toBeTruthy()
  expect(screen.queryByText('synthetic-private-render-value')).toBeNull()
})
