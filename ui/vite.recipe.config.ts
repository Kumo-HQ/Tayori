import { defineConfig } from 'vite'
import { resolve } from 'node:path'

// Deliberately standalone IIFE: the server embeds it under the artifact nonce.
// No agent-provided script, external script tag, or same-origin sandbox access.
export default defineConfig({
  publicDir: false,
  build: {
    outDir: 'dist',
    emptyOutDir: false,
    lib: { entry: resolve('src/artifact-recipe.ts'), name: 'TayoriRecipeRuntime', formats: ['iife'], fileName: () => 'artifact-recipe.js' },
    rollupOptions: { output: { inlineDynamicImports: true } },
  },
})
