import { defineConfig } from 'vite';
export default defineConfig({
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('/node_modules/')) return 'vendor';
          if (id.endsWith('/fixtures.json')) return 'fixtures';
        },
      },
    },
  },
  server: { proxy: {
    '/api/scenarios': {target:'http://127.0.0.1:8002',changeOrigin:true,rewrite:path=>path.replace(/^\/api/,'')},
    '/api': {target:'http://127.0.0.1:8000',changeOrigin:true,rewrite:path=>path.replace(/^\/api/,'')},
  }},
});
