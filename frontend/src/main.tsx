import { QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from '@tanstack/react-router'
import { MotionConfig } from 'framer-motion'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import 'katex/dist/katex.min.css'
import 'mathlive/static.css'

import { router } from '@/app/router'
import { StepUpProvider } from '@/components/auth/StepUpProvider'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { RenderBeacon } from '@/components/RenderBeacon'
import { SessionGate } from '@/features/auth/SessionGate'
import { installGlobalErrorSurface } from '@/lib/boot-errors'
import { initI18n } from '@/lib/i18n'
import { registerPwa } from '@/lib/pwa'
import { queryClient } from '@/lib/query-client'

import './index.css'
import './theme.css'

installGlobalErrorSurface()
registerPwa()

async function bootstrap() {
  try {
    await initI18n()
  } catch {
    // Render anyway; missing translations fall back to keys rather than a blank app.
  }
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <ErrorBoundary>
        <QueryClientProvider client={queryClient}>
          <MotionConfig reducedMotion="user">
            <RenderBeacon />
            <StepUpProvider>
              <SessionGate>
                <RouterProvider router={router} />
              </SessionGate>
            </StepUpProvider>
          </MotionConfig>
        </QueryClientProvider>
      </ErrorBoundary>
    </StrictMode>
  )
}

void bootstrap()
