import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'node:path'

export default defineConfig({
  plugins: [vue()],
  build: {
    outDir: resolve(__dirname, '../src/sullairlink/web/dist'),
    // Hashed assets are served with immutable caching; remove obsolete chunks
    // so repeated builds do not grow the packaged dashboard indefinitely.
    emptyOutDir: true,
  },
})
