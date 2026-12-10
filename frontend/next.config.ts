import type { NextConfig } from 'next';
import { resolve } from 'node:path';

const origin = new URL(process.env.INTERNAL_API_ORIGIN || 'http://127.0.0.1:8200');
if (
  !['http:', 'https:'].includes(origin.protocol) ||
  origin.username ||
  origin.password ||
  origin.pathname !== '/' ||
  origin.search ||
  origin.hash
) {
  throw new Error('INTERNAL_API_ORIGIN must be an HTTP(S) origin without a path or credentials.');
}

const config: NextConfig = {
  output: 'standalone',
  outputFileTracingRoot: resolve('.'),
  turbopack: { root: resolve('.') },
  poweredByHeader: false,
  env: { LEDGERLENS_REWRITE_ORIGIN: origin.origin },
  experimental: { proxyClientMaxBodySize: 64 * 1024 * 1024, cpus: 2, authInterrupts: true },
  devIndicators: false,
  async rewrites() {
    return [{ source: '/api/v1/:path*', destination: `${origin.origin}/api/v1/:path*` }];
  },
};
export default config;
