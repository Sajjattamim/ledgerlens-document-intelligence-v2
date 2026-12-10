import Link from 'next/link';
import { forbidden, redirect } from 'next/navigation';
import { Heading } from '@/components/ui';
import { loginHref } from '@/lib/session-path';
import { readTrainingPackage } from '@/lib/training';

export default async function TrainingPage() {
  const bundle = await readTrainingPackage();
  if (bundle.status === 'signed-out') redirect(loginHref('/evaluation/training'));
  if (bundle.status === 'forbidden') forbidden();
  const back = (
    <Link className="btn" href="/evaluation" prefetch={false}>
      Back to evaluation
    </Link>
  );
  if (bundle.status !== 'ready') {
    return (
      <Heading kicker="Reporting" title="Training data unavailable" action={back}>
        The workspace could not verify the training package. Try again later.
      </Heading>
    );
  }
  return (
    <>
      <Heading kicker="Evaluation / Administrator" title="Training data" action={back}>
        This synthetic dataset tests whether a field label matches its proposed role. It contains no
        customer records.
      </Heading>
      <div className="stack">
        <section className="panel" aria-labelledby="training-splits">
          <div className="panel-head">
            <div>
              <h2 id="training-splits">Dataset splits</h2>
              <p>
                Counts are examples, not invoices. English, Spanish and French variants stay in the same
                split as their source case.
              </p>
            </div>
          </div>
          <dl className="measure-list">
            <div>
              <dt>Training</dt>
              <dd>{bundle.splits.train}</dd>
            </div>
            <div>
              <dt>Validation</dt>
              <dd>{bundle.splits.validation}</dd>
            </div>
            <div>
              <dt>Held-out test</dt>
              <dd>{bundle.splits.test}</dd>
            </div>
          </dl>
        </section>
        <section className="panel" aria-labelledby="training-package">
          <div className="panel-head">
            <div>
              <h2 id="training-package">Offline evaluation bundle</h2>
              <p>
                No model was trained. The included scores measure rule-based predictions on held-out
                examples, not extraction accuracy on customer documents.
              </p>
            </div>
          </div>
          <div className="panel-body stack training-package">
            <p>
              The archive includes labeled training and validation examples, blind test inputs, the
              manifest and baseline reports.
            </p>
            <dl>
              <dt>Archive</dt>
              <dd>
                {bundle.filename} · {bundle.bytes.toLocaleString('en-GB')} bytes
              </dd>
              <dt>SHA-256</dt>
              <dd>
                <code>{bundle.sha256}</code>
              </dd>
            </dl>
            <div>
              <a className="btn primary" href={bundle.downloadUrl} download>
                Download training bundle
              </a>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
