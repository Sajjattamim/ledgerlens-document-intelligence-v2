// Return only paths the operator UI actually serves. Check the raw pathname
// before URL normalization: encoded separators and dot segments aren't routes.
export function safeNext(value: unknown): string {
  if (typeof value !== 'string' || value.length > 4096 || value.includes('\\') || value.includes('#'))
    return '/dashboard';
  if (Array.from(value).some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127))
    return '/dashboard';
  const path = value.split('?', 1)[0];
  if (
    path === '/evaluation/training' ||
    /^\/(dashboard|review|search|reconciliation|evaluation|integrations)$/.test(path) ||
    /^\/documents\/[a-zA-Z0-9_-]+$/.test(path)
  )
    return value;
  return '/dashboard';
}

export function loginHref(next: string) {
  return `/login?${new URLSearchParams({ next: safeNext(next) })}`;
}
