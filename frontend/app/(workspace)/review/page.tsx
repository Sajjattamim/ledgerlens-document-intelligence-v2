import { Heading } from '@/components/ui';
import { DocumentQueue } from '@/components/queue';

export default function ReviewQueue() {
  return (
    <>
      <Heading kicker="Financial control" title="Review queue">
        Inspect missing fields, duplicate invoices and discrepancies against their source.
      </Heading>
      <DocumentQueue review />
    </>
  );
}
