import { defineConfig } from 'vite';

export default defineConfig({
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  build: {
    rollupOptions: {
      output: {
        manualChunks(moduleId) {
          if (moduleId.includes('/node_modules/three/')) return 'three';
          if (moduleId.includes('/node_modules/world-atlas/')) return 'atlas';
        },
      },
    },
  },
});
