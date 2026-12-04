import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [vue(), tailwindcss()],
  base: '/',
  build: {
    outDir: 'dist',
    assetsDir: 'monitor-assets',
    sourcemap: false,
    rolldownOptions: {
      input: 'monitor.html',
      output: {
        entryFileNames(chunk) {
          const safe = chunk.name.replace(/[^A-Za-z0-9_-]/g, '_')
          return `monitor-assets/${safe}-[hash].js`
        },
        chunkFileNames(chunk) {
          const safe = chunk.name.replace(/[^A-Za-z0-9_-]/g, '_')
          return `monitor-assets/${safe}-[hash].js`
        },
      },
    },
  },
  server: {
    proxy: Object.fromEntries(['/monitor-api', '/mcp-admin-api', '/agents-api', '/chat-api', '/console-api', '/api', '/v1', '/knowledge', '/video'].map(path => [path, {
      target: 'http://127.0.0.1:8888', changeOrigin: false,
    }])),
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['tests/setup.ts'],
    include: ['tests/unit/**/*.test.ts', 'tests/components/**/*.test.ts'],
    restoreMocks: true,
  },
})
