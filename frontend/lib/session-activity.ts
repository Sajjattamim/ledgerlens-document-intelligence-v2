import { API, request } from './api';

// Report an input when it happens. A timer, focus change or passive SWR refresh isn't activity.
export function listenForReviewerActivity() {
  const listeners = new AbortController();
  let nextAttempt = 0;
  let pending = false;
  async function report(event: Event) {
    if (!event.isTrusted || document.visibilityState !== 'visible' || pending) return;
    if (event instanceof KeyboardEvent && event.repeat) return;
    const now = performance.now();
    if (now < nextAttempt) return;
    nextAttempt = now + 60_000;
    pending = true;
    try {
      await request<void>(`${API}/auth/activity`, { method: 'POST', signal: listeners.signal });
    } catch {
      // request handles 401. Retry only on new input, never in the background.
    } finally {
      pending = false;
    }
  }
  for (const type of ['pointerdown', 'click', 'keydown', 'wheel']) {
    window.addEventListener(type, report, { capture: true, passive: true, signal: listeners.signal });
  }
  return () => listeners.abort();
}
