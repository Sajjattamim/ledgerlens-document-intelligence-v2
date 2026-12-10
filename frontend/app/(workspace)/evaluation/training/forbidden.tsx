import Link from 'next/link';
import { Heading } from '@/components/ui';

export default function Forbidden() {
  return (
    <Heading
      kicker="Reporting"
      title="Administrator access required"
      action={
        <Link className="btn" href="/evaluation">
          Back to evaluation
        </Link>
      }
    >
      Open this page with a designated administrator’s browser session.
    </Heading>
  );
}
