'use client';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  Files,
  ListChecks,
  Search,
  GitCompareArrows,
  ChartNoAxesColumn,
  Plug,
  Layers,
  ChevronRight,
  PanelLeft,
  Menu,
  X,
} from 'lucide-react';
import { Brand } from './brand';
import { SignOutButton } from './sign-out';
import { WorkspaceAssistant } from '@/components/workspace-assistant';
import { useEffect, useState } from 'react';
import { SWRConfig } from 'swr';
import { ApiError, request } from '@/lib/api';
import { listenForReviewerActivity } from '@/lib/session-activity';

const destinations = [
  { href: '/dashboard', text: 'Document queue', icon: Files },
  { href: '/review', text: 'Review queue', icon: ListChecks },
  { href: '/search', text: 'Search', icon: Search },
  { href: '/reconciliation', text: 'Reconciliation', icon: GitCompareArrows },
  { href: '/evaluation', text: 'Evaluation', icon: ChartNoAxesColumn },
  { href: '/integrations', text: 'Integrations', icon: Plug },
];
const swr = {
  provider: () => new Map(), // Private to this mounted workspace, not the global SWR cache.
  fetcher: request,
  dedupingInterval: 1000,
  errorRetryCount: 3,
  shouldRetryOnError: (e: ApiError) => !e.status || e.status >= 500,
};
function Navigation({ path, close }: { path: string; close: () => void }) {
  return (
    <nav aria-label="Workspace">
      <div className="nav-label">WORKSPACE</div>
      {destinations.map(({ href, text, icon: Icon }) => {
        const reporting = href === '/evaluation' && path === '/evaluation/training';
        const selected =
          path === href || reporting || (href === '/dashboard' && path.startsWith('/documents/'));
        return (
          <div key={href}>
            {href === '/evaluation' && <div className="nav-label separated">REPORTING</div>}
            {href === '/integrations' && <div className="nav-label separated">CONNECTIONS</div>}
            <Link
              href={href}
              aria-current={selected ? (reporting ? 'location' : 'page') : undefined}
              className={`nav-link ${selected ? 'selected' : ''}`}
              onClick={close}
            >
              <Icon size={17} />
              {text}
              {selected && <span className="nav-dot" />}
            </Link>
          </div>
        );
      })}
    </nav>
  );
}

export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const [openedAt, setOpenedAt] = useState<string | null>(null);
  useEffect(listenForReviewerActivity, []);
  useEffect(() => {
    const restored = (e: PageTransitionEvent) => {
      if (e.persisted) window.location.reload();
    };
    window.addEventListener('pageshow', restored);
    return () => window.removeEventListener('pageshow', restored);
  }, []);
  const open = openedAt === path;
  const name =
    destinations.find((d) => d.href === path)?.text ??
    (path === '/evaluation/training'
      ? 'Training data'
      : path.startsWith('/documents/')
        ? 'Document review'
        : 'Workspace');
  return (
    <SWRConfig value={swr}>
      <a href="#main" className="skip">
        Skip to content
      </a>
      <div className="shell">
        <aside className="rail">
          <Brand />
          <div className="rail-context">
            <Layers size={16} />
            <div>
              Finance operations<small>Operator workspace</small>
            </div>
          </div>
          <Navigation path={path} close={() => setOpenedAt(null)} />
          <div className="rail-foot">
            <span className="stitch" /> DOCUMENT INTELLIGENCE
          </div>
        </aside>
        <div className="canvas">
          <header className="mast">
            <div className="mast-left">
              <span className="desk-only">
                <PanelLeft size={17} />
              </span>
              <button
                className="mobile-menu iconbtn"
                onClick={() => setOpenedAt(open ? null : path)}
                aria-label={open ? 'Close navigation' : 'Open navigation'}
                aria-controls="mobile-nav"
                aria-expanded={open}
              >
                {open ? <X /> : <Menu />}
              </button>
              <span className="mast-brand">LedgerLens</span>
              <span className="desk-only">Workspace</span>
              <ChevronRight size={13} />
              <strong>{name}</strong>
            </div>
            <SignOutButton />
          </header>
          {open && (
            <div
              className="mobile-nav"
              id="mobile-nav"
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  setOpenedAt(null);
                  document.querySelector<HTMLButtonElement>('.mobile-menu')?.focus();
                }
              }}
            >
              <Navigation path={path} close={() => setOpenedAt(null)} />
            </div>
          )}
          <main id="main" tabIndex={-1}>
            {children}
          </main>
        </div>
      </div>
      <WorkspaceAssistant />
    </SWRConfig>
  );
}
