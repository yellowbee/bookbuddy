import { defineConfig } from '@playwright/test'

// Runs the built UI (npm run build first) on the real server with a fake model and a throwaway database.
export default defineConfig({
  testDir: 'e2e',
  workers: 1,
  timeout: 30_000,
  use: { baseURL: 'http://localhost:8399', channel: 'msedge', viewport: { width: 1440, height: 900 }, colorScheme: 'light' },
  webServer: {
    command: 'uv run python tests/serve_fake.py 8399',
    cwd: '..',
    url: 'http://localhost:8399/api/state',
    reuseExistingServer: false,
    timeout: 60_000,
  },
})
