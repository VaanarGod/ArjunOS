import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'

// GitHub Pages cannot send response headers, so the browser security policy
// ships as a <meta> tag instead. It is injected at build time only: the dev
// server needs inline scripts for React Refresh, so a strict policy there
// would break `npm run dev`.
const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  // Inline styles are required: React, framer-motion and three.js all set the
  // style attribute, which a bare style-src would block.
  "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
  'font-src https://fonts.gstatic.com',
  "img-src 'self' data:",
  // The only network call the app makes is the public GitHub repo/release read.
  "connect-src 'self' https://api.github.com",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
].join('; ')

function securityMeta(): Plugin {
  return {
    name: 'arjunos-security-meta',
    apply: 'build',
    transformIndexHtml(html) {
      const tag = `<meta http-equiv="Content-Security-Policy" content="${CONTENT_SECURITY_POLICY}" />`
      return html.replace('  </head>', `    ${tag}\n  </head>`)
    },
  }
}

// Change to '/your-repo-name/' for a GitHub Pages project site if needed.
// Using './' with HashRouter keeps assets and navigation stable.
export default defineConfig({
  plugins: [react(), securityMeta()],
  base: './',
})
