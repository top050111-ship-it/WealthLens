import { t as tr } from './i18n'
import { Component, type ReactNode } from 'react'
export default class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidCatch(error: Error) { console.error(JSON.stringify({ event: 'render_error', error_type: error.name })) }
  render() {
    if (this.state.failed) return <main className="shell hosted-shell"><h1>{tr("화면을 표시하지 못했습니다.")}</h1><p>{tr("다시 불러오면 서버 저장본부터 시작합니다. 미저장 변경은 복구되지 않을 수 있습니다.")}</p><button className="primary" onClick={() => window.location.reload()}>{tr("화면 다시 불러오기")}</button></main>
    return this.props.children
  }
}
