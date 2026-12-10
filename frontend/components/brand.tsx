import Link from 'next/link';
import { ScanLine } from 'lucide-react';

export function Brand() {
  return (
    <Link className="brand" href="/" aria-label="LedgerLens home">
      <span className="brand-mark" aria-hidden="true">
        <ScanLine size={23} />
      </span>
      Ledger<span>Lens</span>
    </Link>
  );
}
