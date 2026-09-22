import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

// Order matters: tokens define the variables every later rule consumes.
import '@/styles/tokens.css'
import '@/styles/base.css'
import '@/styles/animations.css'

import App from './App'
import { AuthProvider } from '@/lib/auth'
import { applyPalette, loadPalette } from '@/theme/theme'

// Apply the saved palette before React renders, so there is no flash of the
// default theme on reload.
applyPalette(loadPalette())

const container = document.getElementById('root')
if (!container) {
  throw new Error('Root element #root was not found in index.html.')
}

createRoot(container).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
