import { test } from 'node:test';
import assert from 'node:assert/strict';
import { safeNext, loginHref } from '../lib/session-path.ts';

test('local return paths preserve only recognized workspace destinations', () => {
  for (const path of [
    '/dashboard',
    '/documents/doc-1?page=2&invoice=inv-2',
    '/review',
    '/search?q=page%20one',
    '/reconciliation?result=saved-1',
    '/evaluation',
    '/evaluation/training',
    '/evaluation/training?from=report',
    '/integrations',
  ]) {
    assert.equal(safeNext(path), path);
    assert.equal(new URL(loginHref(path), 'https://local.invalid').searchParams.get('next'), path);
  }
});

test('missing, ambiguous, external or non-workspace targets fall back to the queue', () => {
  for (const path of [
    undefined,
    '',
    ['/review', '/search'],
    'https://example.invalid',
    '//example.invalid',
    '/%2Fexample.invalid',
    '/%252Fexample.invalid',
    '/\\example.invalid',
    '/dashboard/../login',
    '/dashboard%2F..',
    '/documents/..',
    '/api/v1/documents',
    '/api/v1/evaluation/training/download',
    '/evaluation/training/else',
    '/login',
    '/',
    '/not-a-page',
    '/search\n',
  ]) {
    assert.equal(safeNext(path), '/dashboard');
  }
});
