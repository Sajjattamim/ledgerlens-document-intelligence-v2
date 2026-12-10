import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { Brand } from './brand';
import '@/app/public.css';

export function PublicFrame({
  children,
  login = false,
}: {
  children: React.ReactNode;
  login?: boolean;
}) {
  return (
    <div className="public-site">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="public-mast">
        <div className="public-width public-bar">
          <Brand />
          <nav aria-label="Public navigation">
            <Link href="/#workflow">How it works</Link>
            {!login && (
              <Link className="mast-login" href="/login">
                Sign in <ArrowRight size={16} aria-hidden="true" />
              </Link>
            )}
          </nav>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="public-width public-main">
        {children}
      </main>
      <footer className="public-width public-foot">
        <span>LedgerLens</span>
        <span>Financial document review</span>
      </footer>
    </div>
  );
}
