import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  base: './',
  plugins: [react()],
  build: {
    // Keep bundles readable inside the embedded Android assets to simplify debugging
    minify: false,
    sourcemap: true,
  },
})
