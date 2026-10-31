import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'node:path'

export default defineConfig({
  plugins: [vue()],
  build: {
    outDir: resolve(__dirname, '../src/sullairlink/web/dist'),
    // Keep prior hashed assets available while an already-running Python
    // server finishes serving its startup-cached index.html.
    emptyOutDir: false,
  },
})
