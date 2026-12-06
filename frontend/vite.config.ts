import { defineConfig, createLogger } from 'vite';
import react from '@vitejs/plugin-react';

const logger = createLogger();
const originalError = logger.error;
logger.error = (msg, options) => {
  if (
    msg.includes('ws proxy error') ||
    msg.includes('ws proxy socket error') ||
    msg.includes('ECONNABORTED') ||
    msg.includes('ECONNRESET')
  ) {
    return;
  }
  originalError(msg, options);
};

const API_TARGET = process.env.VITE_API_TARGET || 'http://127.0.0.1:8000';
const WS_TARGET = API_TARGET.replace(/^http/, 'ws');

export default defineConfig({
  customLogger: logger,
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: API_TARGET,
        changeOrigin: true,
      },
      '/ws': {
        target: WS_TARGET,
        ws: true,
        changeOrigin: true,
      },
    },
  },
});
