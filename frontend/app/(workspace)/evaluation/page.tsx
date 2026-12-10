import { Evaluation } from '@/components/evaluation';
import { readTrainingPackage } from '@/lib/training';

export default async function Page() {
  const training = await readTrainingPackage();
  return <Evaluation trainingAvailable={training.status === 'ready'} />;
}
