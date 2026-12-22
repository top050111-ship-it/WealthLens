import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import ErrorBoundary from './ErrorBoundary'
import HostedWorkspace from './HostedWorkspace'
import SharedView from './SharedView'
import DemoApp from './DemoApp'
import Language from './Language'
import PreviewNotice from './PreviewNotice'
import Attribution from './Attribution'
import './styles.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Language>{()=><><ErrorBoundary>{window.location.pathname !== '/demo' && document.querySelector('meta[name="wealthlens-preview"][content="synthetic-only"]') && <PreviewNotice/>}{window.location.pathname==='/demo'?<DemoApp/>:window.location.pathname==='/shared'?<SharedView/>:document.querySelector('meta[name="wealthlens-mode"][content="hosted"]') ? <HostedWorkspace /> : <App />}</ErrorBoundary><Attribution/></>}</Language>
  </StrictMode>,
)
