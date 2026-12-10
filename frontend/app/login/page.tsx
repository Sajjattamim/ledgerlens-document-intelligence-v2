import type { Metadata } from 'next';
import { PublicFrame } from '@/components/public-frame';
import { LoginForm } from '@/components/login-form';
import { safeNext } from '@/lib/session-path';

export const metadata: Metadata = { title: 'Sign in · LedgerLens', robots: { index: false } };

export default async function Login({
  searchParams,
}: {
  searchParams: Promise<{ next?: string | string[] }>;
}) {
  const destination = safeNext((await searchParams).next);
  return (
    <PublicFrame login>
      <div className="login-grid">
        <section className="login-intro" aria-labelledby="login-heading">
          <p className="public-label">
            <span className="stitch" aria-hidden="true" /> Operator workspace
          </p>
          <h1 id="login-heading">Sign in to LedgerLens</h1>
          <p className="public-lead">
            Use your existing workspace account to open the document queue or return to the record you
            were reviewing.
          </p>
        </section>
        <LoginForm destination={destination} />
      </div>
    </PublicFrame>
  );
}
