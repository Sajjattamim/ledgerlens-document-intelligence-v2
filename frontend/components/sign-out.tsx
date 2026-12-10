'use client';

import { useState } from 'react';
import { useSWRConfig } from 'swr';
import { LogOut } from 'lucide-react';
import { messageOf, signOut } from '@/lib/api';
import { useInteractive } from '@/lib/interactive';

export function SignOutButton() {
  const { cache } = useSWRConfig();
  const ready = useInteractive();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function endSession() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await signOut();
      for (const key of cache.keys()) cache.delete(key);
      window.location.replace('/');
    } catch (e) {
      setError(messageOf(e));
      setBusy(false);
    }
  }
  return (
    <div className="sign-out">
      <button className="btn" type="button" disabled={!ready || busy} onClick={endSession}>
        <LogOut size={15} aria-hidden="true" />
        {busy ? 'Signing out…' : 'Sign out'}
      </button>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
