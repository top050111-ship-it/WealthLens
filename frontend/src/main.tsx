import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import HostedWorkspace from './HostedWorkspace'
import './styles.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {document.querySelector('meta[name="wealthlens-mode"][content="hosted"]') ? <HostedWorkspace /> : <App />}
  </StrictMode>,
)
