import type { Metadata } from 'next';
import { Shell } from '@/components/shell';
import '../register.css';
import '../review.css';
import '../reporting.css';

export const metadata: Metadata = { title: 'Operator workspace · LedgerLens', robots: { index: false } };
export const dynamic = 'force-dynamic';

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  return <Shell>{children}</Shell>;
}
