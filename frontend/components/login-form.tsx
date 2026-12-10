'use client';

import { useRef, useState, type FormEvent } from 'react';
import { ArrowRight } from 'lucide-react';
import { signIn, messageOf } from '@/lib/api';
import { useInteractive } from '@/lib/interactive';

export function LoginForm({ destination }: { destination: string }) {
  const ready = useInteractive();
  const password = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !ready) return;
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      await signIn(String(fields.get('username')), String(fields.get('password')));
      // Full navigation validates the cookie on the destination request and
      // keeps both credentials and the CSRF token out of browser storage.
      window.location.replace(destination);
    } catch (e) {
      setError(messageOf(e));
      setBusy(false);
    } finally {
      if (password.current) password.current.value = '';
    }
  }

  return (
    <form className="login-form" method="post" onSubmit={submit} aria-labelledby="account-title">
      <h2 id="account-title">Workspace account</h2>
      <fieldset className="plain" disabled={!ready || busy}>
        <label className="field">
          Username
          <input
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            required
          />
        </label>
        <label className="field">
          Password
          <input
            ref={password}
            type="password"
            name="password"
            autoComplete="current-password"
            required
          />
        </label>
        <button type="submit" className="btn primary">
          {busy ? 'Signing in…' : 'Sign in'} <ArrowRight size={17} aria-hidden="true" />
        </button>
      </fieldset>
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      <noscript>
        <p>Enable JavaScript to sign in.</p>
      </noscript>
      <p className="hint">For account access, contact your workspace operator.</p>
    </form>
  );
}
