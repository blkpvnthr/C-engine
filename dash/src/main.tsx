import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider } from 'react-router-dom'
import { LoginGate } from './app/LoginGate'
import { router } from './router'
import './features/trading/theme.css'

const root = document.getElementById('root')
if (!root) throw new Error('#root not found')

createRoot(root).render(
  <StrictMode>
    <LoginGate>
      <RouterProvider router={router} />
    </LoginGate>
  </StrictMode>,
)
