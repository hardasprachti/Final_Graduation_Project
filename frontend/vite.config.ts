/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const api = ['auth', 'questions', 'drafts', 'pulses', 'themes', 'reviews', 'sources', 'claims', 'actions',
  'explainers', 'runs', 'health']

export default defineConfig({
  plugins: [react()],
  server: { proxy: Object.fromEntries(api.map((name) => [`/${name}`, 'http://localhost:8000'])) },
  test: { environment: 'jsdom' },
})
