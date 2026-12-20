import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// base: './' — dist/ раздаётся FastAPI статикой,
// поэтому все ассеты должны ссылаться относительными путями.
export default defineConfig({
  base: './',
  plugins: [react()],
  build: {
    outDir: 'dist',
  },
  server: {
    proxy: {
      // Dev-прокси к живому бэкенду (:8770, override — FAMILYTREE_PORT).
      // /api — REST (дерево, люди, настройки UI);
      // /media — раздача data/media (фото/видео/доки по относительным
      // путям /media/<person_id>/<файл>, роут serve_media в api.py).
      '/api': {
        target: 'http://127.0.0.1:8770',
        changeOrigin: true,
      },
      '/media': {
        target: 'http://127.0.0.1:8770',
        changeOrigin: true,
      },
    },
  },
})
