import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath, URL } from 'node:url'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // Vite exposes .env values on `import.meta.env`, not `process.env`, so the
  // config file has to load them explicitly. Prefix '' so VITE_API_TARGET is
  // picked up from .env / .env.local without needing to be inlined into the
  // client bundle.
  const env = loadEnv(mode, process.cwd(), '')
  const apiTarget = env.VITE_API_TARGET || 'http://127.0.0.1:8000'

  return {
  plugins: [react()],

  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },

  server: {
    // Override with VITE_PORT (in .env.local) if 5173 is already taken.
    port: Number(env.VITE_PORT) || 5173,
    // Proxy the API in development so the browser sees one origin. Avoids CORS
    // preflights entirely and lets the client use relative URLs unchanged in
    // production behind a reverse proxy.
    proxy: {
      '/api': {
        // Override with VITE_API_TARGET (in .env.local) when the backend runs
        // on another port, e.g. because something else already holds 8000.
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },

  build: {
    target: 'es2022',
    cssCodeSplit: true,
    // Source maps make a production stack trace readable without shipping
    // meaningfully larger JS to users (maps are only fetched by devtools).
    sourcemap: true,
    rollupOptions: {
      output: {
        // Split the router and React runtime into their own chunk: they change
        // far less often than application code, so a deploy does not
        // invalidate them in users' caches.
        manualChunks: {
          'react-vendor': ['react', 'react-dom', 'react-router-dom'],
        },
      },
    },
    chunkSizeWarningLimit: 600,
  },

  // Pre-bundle these once at dev-server start instead of discovering them on
  // first request, which otherwise causes a full page reload mid-session.
  optimizeDeps: {
    include: ['react', 'react-dom', 'react-router-dom'],
  },
  }
})
