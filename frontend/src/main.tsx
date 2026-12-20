import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import ErrorBoundary from './ErrorBoundary'
import HostedWorkspace from './HostedWorkspace'
import './styles.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>{document.querySelector('meta[name="wealthlens-mode"][content="hosted"]') ? <HostedWorkspace /> : <App />}</ErrorBoundary>
  </StrictMode>,
)
