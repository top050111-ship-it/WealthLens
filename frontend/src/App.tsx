export default function App() {
  return (
    <>
      <header className="masthead">
        <div className="frame">
          <span className="wordmark">WealthLens</span>
          <span className="environment">Phase 0 · 로컬 개발</span>
        </div>
      </header>
      <main className="frame dashboard" aria-labelledby="dashboard-title">
        <h1 id="dashboard-title">자산 대시보드</h1>
        <p className="intro">자산을 목적별로 정리하고, 현재의 계획이 미래에 어떤 차이를 만드는지 살펴봅니다.</p>
        <section className="empty-state" aria-labelledby="empty-state-title">
          <h2 id="empty-state-title">아직 표시할 자산이 없습니다</h2>
          <p>계좌 등록, 파일 가져오기와 자산 전망은 이후 단계에서 제공됩니다.</p>
        </section>
      </main>
    </>
  )
}
