import { NextRequest, NextResponse } from 'next/server';
import { loginHref } from '@/lib/session-path';

// Validated as a bare HTTP(S) origin in next.config.ts. Use the SAME fixed
// destination as the API rewrite; never derive the upstream from request headers.
const upstream = process.env.LEDGERLENS_REWRITE_ORIGIN!;
const sessionCookie = '__Host-ledgerlens_session';
const privateHeaders = { 'Cache-Control': 'private, no-store' };

async function guardPage(req: NextRequest) {
  const toLogin = () =>
    NextResponse.redirect(new URL(loginHref(req.nextUrl.pathname + req.nextUrl.search), req.url), {
      status: 303,
      headers: privateHeaders,
    });
  const headers = new Headers();
  const cookie = req.cookies.get(sessionCookie)?.value;
  if (cookie) headers.set('Cookie', `${sessionCookie}=${encodeURIComponent(cookie)}`);
  const basic = req.headers.get('authorization');
  if (basic && /^Basic [A-Za-z0-9+/]+=*$/i.test(basic)) headers.set('Authorization', basic);
  if (!headers.has('Cookie') && !headers.has('Authorization')) return toLogin();

  try {
    const check = await fetch(`${upstream}/api/v1/session`, {
      headers,
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(5000),
    });
    if (check.status === 401 || check.status === 403) return toLogin();
    // Only the API decides identity/expiry. Do not serialize its session or
    // forward its headers (in particular the CSRF token) into the page.
    if (check.status === 200 && (await check.json())?.user)
      return NextResponse.next({ headers: privateHeaders });
  } catch {
    // An unavailable verifier is not an authenticated session.
  }
  return new NextResponse('The workspace is temporarily unavailable. Please try again.', {
    status: 503,
    headers: { ...privateHeaders, 'Retry-After': '5', 'Content-Type': 'text/plain; charset=utf-8' },
  });
}

// External rewrites change Host. A configured API expects the real browser
// Origin, not the new upstream Host. Caddy's direct /api route bypasses Next.
function proxyAPI(req: NextRequest) {
  if (['GET', 'HEAD', 'OPTIONS'].includes(req.method)) return NextResponse.next();
  const deny = () =>
    NextResponse.json({ detail: 'Cross-origin changes are disabled.' }, { status: 403 });
  if (req.headers.get('sec-fetch-site') === 'cross-site') return deny();
  if (Number(req.headers.get('content-length')) > 64 * 1024 * 1024)
    return NextResponse.json({ detail: 'Request exceeds the upload limit.' }, { status: 413 });
  const origin = req.headers.get('origin');
  if (!origin) return NextResponse.next(); // Non-browser clients; API still enforces its own checks.
  const host = req.headers.get('host');
  try {
    const expected = process.env.LEDGERLENS_ORIGIN?.replace(/\/$/, '');
    if (expected) {
      // Trust only the operator's canonical public origin, never a forwarded
      // host or a lookalike caller-supplied origin. Do not translate it.
      if (origin !== expected || new URL(expected).origin !== expected) return deny();
      return NextResponse.next();
    }
    if (!host || new URL(`${req.nextUrl.protocol}//${host}`).origin !== origin) return deny();
  } catch {
    return deny();
  }
  // Without a configured public origin the API checks its own Host. Keep the
  // existing host-based behavior, but only after the incoming same-origin check.
  const headers = new Headers(req.headers);
  headers.set('origin', upstream);
  return NextResponse.next({ request: { headers } });
}

export function proxy(req: NextRequest) {
  return req.nextUrl.pathname.startsWith('/api/') ? proxyAPI(req) : guardPage(req);
}
export const config = {
  matcher: [
    '/api/v1/:path*',
    '/dashboard/:path*',
    '/documents/:path*',
    '/review/:path*',
    '/search/:path*',
    '/reconciliation/:path*',
    '/evaluation/:path*',
    '/integrations/:path*',
  ],
};
