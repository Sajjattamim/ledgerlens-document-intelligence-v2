import { Heading } from '@/components/ui';
import { UploadAction } from '@/components/upload';
import { OperationsMatrix } from '@/components/operations-matrix';
import { DocumentQueue } from '@/components/queue';
export default function Page() {
  return (
    <>
      <Heading kicker="Document operations" title="Document queue" action={<UploadAction />}>
        Track incoming files and open a document to review its evidence.
      </Heading>
      <DocumentQueue />
      <OperationsMatrix />
    </>
  );
}
