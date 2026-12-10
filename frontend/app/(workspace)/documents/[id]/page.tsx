import { DocumentView } from '@/components/document';
import { positiveInt } from '@/lib/display';

export default async function Page({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ page?: string; invoice?: string }>;
}) {
  const [{ id }, q] = await Promise.all([params, searchParams]);
  const n = q.page ? positiveInt(q.page) : undefined;
  return <DocumentView key={`${id}:${n}:${q.invoice}`} id={id} startPage={n} startInvoice={q.invoice} />;
}
