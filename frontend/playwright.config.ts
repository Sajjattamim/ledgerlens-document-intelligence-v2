import { defineConfig } from '@playwright/test';

if (process.env.UI_TEST_ISOLATED !== '1')
  throw new Error('Use npm run test:ui to provision an isolated workspace.');
const port = Number(process.env.UI_TEST_PORT),
  apiPort = Number(process.env.UI_TEST_API_PORT);
const url = `http://127.0.0.1:${port}`,
  origin = `http://127.0.0.1:${apiPort}`;
const py = JSON.stringify(process.env.LEDGERLENS_TEST_PYTHON);
export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.ts',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 80_000,
  expect: { timeout: 8000 },
  use: {
    baseURL: url,
    trace: 'off',
    screenshot: process.env.UI_TEST_SCREENSHOTS === '1' ? 'on' : 'only-on-failure',
    launchOptions: process.env.CHROMIUM_EXECUTABLE
      ? { executablePath: process.env.CHROMIUM_EXECUTABLE }
      : {},
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 960 } } },
    {
      name: 'mobile',
      use: {
        viewport: { width: 390, height: 844 },
        isMobile: true,
        hasTouch: true,
        deviceScaleFactor: 1,
      },
    },
  ],
  webServer: [
    {
      name: 'API',
      command: `${py} -m uvicorn ledgerlens.api:create_app --factory --host 127.0.0.1 --port ${apiPort}`,
      url: `${origin}/health/ready`,
      reuseExistingServer: false,
    },
    {
      name: 'Worker',
      command: `${py} scripts/test-worker.py`,
      wait: { stdout: /Worker ready/ },
      reuseExistingServer: false,
    },
    {
      name: 'Next',
      command:
        process.env.UI_TEST_PRODUCTION === '1'
          ? 'npm start'
          : `npm run dev -- --hostname 127.0.0.1 --port ${port}`,
      env: {
        PORT: String(port),
        HOSTNAME: '127.0.0.1',
        NODE_ENV: process.env.UI_TEST_PRODUCTION === '1' ? 'production' : 'development',
      },
      url,
      reuseExistingServer: false,
      timeout: 100_000,
    },
  ],
});
