import { CompareView } from '@/components/compare';
export default async function Page({ searchParams }: { searchParams: Promise<{ result?: string }> }) {
  const { result } = await searchParams;
  return <CompareView key={result ?? ''} initial={result} />;
}
