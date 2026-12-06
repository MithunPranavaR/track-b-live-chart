import { defineConfig, createLogger, loadEnv } from 'vite';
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

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const apiTarget = env.VITE_API_TARGET || 'http://127.0.0.1:8000';
  const wsTarget = apiTarget.replace(/^http/, 'ws');
  return {
    customLogger: logger,
    plugins: [react()],
    server: {
      proxy: {
        '/api': {
          target: apiTarget,
          changeOrigin: true,
        },
        '/ws': {
          target: wsTarget,
          ws: true,
          changeOrigin: true,
        },
      },
    },
  };
});
