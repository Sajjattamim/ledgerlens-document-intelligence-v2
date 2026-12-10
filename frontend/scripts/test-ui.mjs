// Never run destructive UI scenarios against an operator's workspace.
// Provision a disposable local account and a new, local-only backend per run.
import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { copyFile, mkdir, mkdtemp, rm } from 'node:fs/promises';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
process.chdir(root);
const runtime = resolve('.runtime');
await mkdir(runtime, { recursive: true, mode: 0o700 });
const dir = await mkdtemp(`${runtime}/ui-`);
const python =
  process.env.LEDGERLENS_TEST_PYTHON ||
  (existsSync('../.venv/bin/python') ? resolve('../.venv/bin/python') : 'python3');
const apiPort = Number(process.env.UI_TEST_API_PORT || 18271),
  uiPort = Number(process.env.UI_TEST_PORT || 3321);
const env = {
  ...process.env,
  UI_TEST_ISOLATED: '1',
  UI_TEST_API_PORT: `${apiPort}`,
  UI_TEST_PORT: `${uiPort}`,
  LEDGERLENS_TEST_PYTHON: python,
  LEDGERLENS_DATA: dir,
  LEDGERLENS_USERS: `${dir}/users.json`,
  DATABASE_URL: `sqlite:///${dir}/ui.sqlite`,
  LEDGERLENS_REPORT: `${dir}/evaluation.json`,
  LEDGERLENS_LLM_ENABLED: '0',
  OMP_THREAD_LIMIT: '1',
  PYTHONPATH: resolve('../backend'),
  PYTHONDONTWRITEBYTECODE: '1',
  UI_TEST_USER: 'ui-reviewer',
  UI_TEST_READER: 'ui-reader',
  UI_TEST_READER_SECRET: randomBytes(24).toString('base64url'),
  LEDGERLENS_INTEGRATION_ADMINS: 'ui-reviewer',
  LEDGERLENS_ORIGIN: `http://127.0.0.1:${uiPort}`,
  UI_TEST_SECRET: randomBytes(24).toString('base64url'),
  NEXT_TELEMETRY_DISABLED: '1',
  INTERNAL_API_ORIGIN: `http://127.0.0.1:${apiPort}`,
};
try {
  // A production build bakes its rewrite destination. Refuse to test against
  // one pointing at a real workspace even if that service is on loopback.
  if (process.env.UI_TEST_PRODUCTION === '1') {
    const routes = JSON.parse(readFileSync('.next/routes-manifest.json', 'utf8'));
    const rewrites = Array.isArray(routes.rewrites)
      ? routes.rewrites
      : Object.values(routes.rewrites).flat();
    const rule = rewrites.find((r) => r.source === '/api/v1/:path*');
    if (rule?.destination !== `${env.INTERNAL_API_ORIGIN}/api/v1/:path*`)
      throw Error(
        `Build with INTERNAL_API_ORIGIN=${env.INTERNAL_API_ORIGIN} before running production UI tests.`,
      );
  }
  // The release is generated, not tracked. Use the same offline packager as the
  // API image, always targeting this run's private store (never reports/ or public/).
  if (process.env.UI_TEST_REPORT) await copyFile(process.env.UI_TEST_REPORT, env.LEDGERLENS_REPORT);
  const release = spawnSync(python, ['-B', '-m', 'training.package', '--out', `${dir}/training`], {
    cwd: resolve('..'),
    env,
    stdio: 'inherit',
    timeout: 30_000,
  });
  if (release.status !== 0) throw Error('Could not prepare the isolated synthetic training release.');
  const init = spawnSync(
    python,
    [
      '-c',
      [
        'import os',
        'from pathlib import Path',
        'from ledgerlens.accounts import save_user',
        "users = Path(os.environ['LEDGERLENS_USERS'])",
        "save_user(users, os.environ['UI_TEST_USER'], os.environ['UI_TEST_SECRET'])",
        "save_user(users, os.environ['UI_TEST_READER'], os.environ['UI_TEST_READER_SECRET'])",
      ].join('\n'),
    ],
    { env, stdio: 'inherit' },
  );
  if (init.status !== 0)
    throw Error('Could not provision isolated backend. Install backend requirements first.');
  const runner = spawn(
    process.execPath,
    ['node_modules/@playwright/test/cli.js', 'test', ...process.argv.slice(2)],
    { env, stdio: 'inherit' },
  );
  for (const sig of ['SIGINT', 'SIGTERM']) process.once(sig, () => runner.kill(sig));
  process.exitCode = await new Promise((res, reject) => {
    runner.on('error', reject);
    runner.on('exit', (code) => res(code ?? 1));
  });
} finally {
  await rm(dir, { recursive: true, force: true });
}
