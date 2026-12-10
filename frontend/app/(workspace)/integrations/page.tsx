import type { Metadata } from 'next';
import { Integrations } from '@/components/integrations';
import '../../integrations.css';

export const metadata: Metadata = { title: 'Integration Center · LedgerLens' };

export default function Page() {
  return <Integrations />;
}
