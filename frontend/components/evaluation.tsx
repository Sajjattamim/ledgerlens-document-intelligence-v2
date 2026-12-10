'use client';
import { useState } from 'react';
import useSWR from 'swr';
import Link from 'next/link';
import { RefreshCw } from 'lucide-react';
import { API } from '@/lib/api';
import { datetime, label, titleCase } from '@/lib/display';
import { Empty, Heading, Loading, Problem } from './ui';

type Report = Record<string, unknown>;
const obj = (v: unknown): Report =>
  v && typeof v === 'object' && !Array.isArray(v) ? (v as Report) : {};
const num = (v: unknown, suffix = '') =>
  typeof v === 'number' && Number.isFinite(v)
    ? `${v.toLocaleString('en-GB', { maximumFractionDigits: 3 })}${suffix}`
    : 'Not reported';
const pct = (v: unknown) =>
  typeof v === 'number' && Number.isFinite(v)
    ? `${(v * 100).toLocaleString('en-GB', { maximumFractionDigits: 2 })}%`
    : 'Not reported';
function Cohort({ name, value }: { name: string; value: unknown }) {
  const c = obj(value),
    p = obj(c.processing),
    quality = obj(c.quality),
    fields = obj(quality.fields);
  const metrics =
    name === 'corrupt'
      ? [
          ['Attempted', num(c.attempted)],
          ['Rejected', num(c.rejected)],
          ['Rejection rate', pct(c.rejection_rate)],
          ['Unexpected failures', num(c.unexpected_failures)],
          ['Median duration', num(c.p50_s, ' s')],
        ]
      : [
          ['Documents attempted', num(p.attempted)],
          ['Processing success', pct(p.success_rate)],
          ['Processing failure', pct(p.failure_rate)],
          ['Field accuracy', pct(fields.accuracy)],
          ['Median duration', num(p.p50_s, ' s')],
          ['95th percentile', num(p.p95_s, ' s')],
        ];
  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <div className="eyebrow">Measured cohort</div>
          <h2>{titleCase(name)}</h2>
        </div>
      </div>
      <dl className="measure-list">
        {metrics.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      {Object.keys(obj(quality.by_field)).length > 0 && (
        <details className="disclose">
          <summary>Field accuracy breakdown</summary>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Field</th>
                  <th>Correct</th>
                  <th>Labeled</th>
                  <th>Accuracy</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(obj(quality.by_field)).map(([k, v]) => (
                  <tr key={k}>
                    <td>{label(k)}</td>
                    <td>{num(obj(v).correct)}</td>
                    <td>{num(obj(v).labeled)}</td>
                    <td>{pct(obj(v).accuracy)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}
export function Evaluation({ trainingAvailable }: { trainingAvailable: boolean }) {
  const { data, error, mutate, isValidating } = useSWR<{ available: boolean; report: Report | null }>(
    `${API}/evaluation`,
  );
  const [open, setOpen] = useState(false);
  const report = data?.available ? data.report : null;
  return (
    <>
      <Heading
        kicker="Reporting"
        title="Evaluation"
        action={
          <div className="row-actions">
            {trainingAvailable && (
              <Link href="/evaluation/training" prefetch={false} className="btn">
                Training data
              </Link>
            )}
            <button className="btn" onClick={() => void mutate()} disabled={isValidating}>
              <RefreshCw size={15} />
              Refresh report
            </button>
          </div>
        }
      >
        Measured extraction quality and processing performance from the published benchmark.
      </Heading>
      {error && <Problem error={error} retry={() => mutate()} heading="Report unavailable" />}
      {!error && !data && <Loading>Loading evaluation…</Loading>}
      {data && !report && (
        <div className="panel">
          <Empty title="No evaluation published">
            The API has no benchmark report. Metrics will appear after an evaluation run is published.
          </Empty>
        </div>
      )}
      {report && (
        <div className="stack">
          <div className="report-stamp">
            <div className="eyebrow">Published run</div>
            <strong>
              {typeof report.pipeline === 'string' ? report.pipeline : 'Evaluation report'}
            </strong>
            {typeof report.started_utc === 'string' && (
              <time dateTime={report.started_utc}>{datetime(report.started_utc)}</time>
            )}
          </div>
          {Object.entries(obj(report.cohorts)).map(([k, v]) => (
            <Cohort key={k} name={k} value={v} />
          ))}
          <details className="panel disclose" onToggle={(e) => setOpen(e.currentTarget.open)}>
            <summary>Full evaluation JSON</summary>
            {open && (
              <div className="json-block">
                <pre aria-label="Evaluation JSON">{JSON.stringify(report, null, 2)}</pre>
              </div>
            )}
          </details>
        </div>
      )}
    </>
  );
}
