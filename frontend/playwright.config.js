import { defineConfig } from '@playwright/test'
import { fileURLToPath } from 'node:url'

const project = fileURLToPath(new URL('../', import.meta.url))
const python = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python'
const apiPort = Number(process.env.REVIEW_TEST_API_PORT || 8018)
const webPort = Number(process.env.REVIEW_TEST_WEB_PORT || 5178)
const webMode = process.env.REVIEW_TEST_PREVIEW === '1' ? 'preview' : 'dev'
const apiUrl = `http://127.0.0.1:${apiPort}`
const webUrl = `http://127.0.0.1:${webPort}`

export default defineConfig({
  testDir: 'tests',
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  timeout: 90_000,
  use: {
    baseURL: webUrl,
    channel: 'chrome',
    launchOptions: { args: ['--no-proxy-server'] },
    acceptDownloads: true,
    actionTimeout: 10_000,
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command: `"${python}" -B -X utf8 frontend/tests/api_server.py ${apiPort}`,
      cwd: project,
      url: apiUrl + '/openapi.json',
    },
    {
      command: `npm run ${webMode} -- --port ${webPort}`,
      url: webUrl,
      env: { REVIEW_API_TARGET: apiUrl },
    },
  ],
})
