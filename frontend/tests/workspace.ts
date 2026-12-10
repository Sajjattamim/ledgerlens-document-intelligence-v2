import { test as base, expect, type APIRequestContext } from '@playwright/test';

type WorkspaceState = Awaited<ReturnType<APIRequestContext['storageState']>>;

// Operator scenarios share an API-issued login within this isolated worker.
// Keep the cookie jar in memory; never record a trace or a storage-state file.
export const test = base.extend<object, { workspaceState: WorkspaceState }>({
  workspaceState: [
    async ({ playwright }, provide, workerInfo) => {
      const baseURL = workerInfo.project.use.baseURL!;
      const client = await playwright.request.newContext({ baseURL });
      try {
        const login = await client.post('/api/v1/auth/login', {
          headers: { Origin: baseURL, 'X-LedgerLens-Request': 'browser' },
          data: { username: process.env.UI_TEST_USER, password: process.env.UI_TEST_SECRET },
        });
        expect(login.status()).toBe(200);
        await provide(await client.storageState());
      } finally {
        await client.dispose();
      }
    },
    { scope: 'worker' },
  ],
  storageState: async ({ workspaceState }, provide) => {
    await provide(workspaceState);
  },
});
export { expect };
