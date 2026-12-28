import { fileURLToPath, URL } from 'node:url'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// The C-Engine trading dashboard talks ONLY to the operational gateway via the
// same-origin `/trading-api` proxy → the OCI gateway on 127.0.0.1:8793, reached over
// an authorized SSH tunnel in dev (`ssh -L 8793:127.0.0.1:8793 cengine`) and an
// authorization-gated nginx `location /trading-api/` in prod (deploy/nginx-trading-gateway.conf).
// `ws: true` upgrades the live-terminal / events sockets. The Supabase bearer (if any)
// is attached by the trading client and never crosses hosts; no broker/SSH credential
// ever reaches the browser.

function glacialPublicHomepage(): Plugin {
  return {
    name: 'glacial-public-homepage',
    configureServer(server) {
      server.middlewares.use((req, _res, next) => {
        if (req.url === '/') req.url = '/landing/index.html'
        next()
      })
    },
    configurePreviewServer(server) {
      server.middlewares.use((req, _res, next) => {
        if (req.url === '/') req.url = '/landing/index.html'
        next()
      })
    },
  }
}

export default defineConfig({
  plugins: [react(), glacialPublicHomepage()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    // Distinct from the OS-embedded dashboard dev server (:5178) so both can run.
    port: 5180,
    strictPort: true,
    proxy: {
      '/trading-api': {
        target: 'http://127.0.0.1:8793',
        changeOrigin: true,
        ws: true,
        rewrite: (p) => p.replace(/^\/trading-api/, ''),
      },
    },
  },
})
