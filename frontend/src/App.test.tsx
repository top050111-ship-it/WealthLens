import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import App from './App'

test('the Phase 0 entry point presents an accessible empty dashboard', () => {
  const html = renderToStaticMarkup(<App />)

  expect(html).toMatch(/<main [^>]*aria-labelledby="dashboard-title"/)
  expect(html).toContain('<h1 id="dashboard-title">자산 대시보드</h1>')
  expect(html).toContain('<h2 id="empty-state-title">아직 표시할 자산이 없습니다</h2>')
})
