import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  // Hatch build sets VITE_BASE=/ (scripts/pack_site.sh); GitHub Pages keeps the repo path
  base: process.env.VITE_BASE || '/wsjpro-bankruptcy-monitor/',
})
