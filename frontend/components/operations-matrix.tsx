'use client';

import Link from 'next/link';
import { useState, useSyncExternalStore } from 'react';
import useSWR from 'swr';
import { API, request } from '@/lib/api';
import { detailHref, titleCase } from '@/lib/display';
import { useInteractive } from '@/lib/interactive';
import { statuses, type Status } from '@/lib/types';
import { Badge, Loading, Problem } from './ui';
import '@/app/operations.css';

type Counts = Record<Status | 'needs_review' | 'attention' | 'total', number>;
interface Job {
  document_id: string;
  filename: string;
  kind: 'document' | 'retry' | 'recheck';
  run_id: string | null;
  status: Status;
  stage: string;
  attempts: number;
  pages_done: number;
  lease_expired: boolean | null;
  timeline: { at: string; stage: string }[];
}
interface Matrix {
  as_of: string;
  summary: Counts;
  formats: (Counts & { format: string })[];
  rechecks: Record<Status, number>;
  active_total: number;
  active_jobs: Job[];
}
const columns = [...statuses, 'needs_review', 'total'] as const;
const motionQuery = '(prefers-reduced-motion: reduce)';
function subscribeMotion(change: () => void) {
  const query = window.matchMedia(motionQuery);
  query.addEventListener('change', change);
  return () => query.removeEventListener('change', change);
}
const prefersStill = () => window.matchMedia(motionQuery).matches;
const serverStill = () => true;
function Time({ value }: { value: string }) {
  return <time dateTime={value}>{value.replace('T', ' ').replace(/\.\d+(?:Z|\+00:00)$/, ' UTC')}</time>;
}

export function OperationsMatrix() {
  const ready = useInteractive();
  const reduced = useSyncExternalStore(subscribeMotion, prefersStill, serverStill);
  const [automatic, setAutomatic] = useState<boolean | null>(null);
  const running = automatic ?? !reduced;
  const { data, error, isValidating, mutate } = useSWR<Matrix>(`${API}/operations/matrix`, request, {
    refreshInterval: (last) => (!running ? 0 : last?.active_total ? 3000 : 15000),
    refreshWhenHidden: false,
    refreshWhenOffline: false,
    revalidateOnFocus: running,
    revalidateOnReconnect: running,
    shouldRetryOnError: false,
  });
  return (
    <section className="panel ops-matrix" aria-labelledby="ops-matrix-title">
      <div className="panel-head">
        <div>
          <div className="eyebrow">Workspace processing</div>
          <h2 id="ops-matrix-title">Processing matrix</h2>
          <p>Counts cover the whole register, not the current page or filter.</p>
        </div>
        <div className="row-actions">
          <button
            className="btn small"
            type="button"
            disabled={!ready}
            onClick={() => {
              setAutomatic(!running);
              if (!running) void mutate();
            }}
          >
            {running ? 'Pause updates' : 'Resume updates'}
          </button>
          <button
            className="btn small"
            type="button"
            disabled={!ready || isValidating}
            onClick={() => void mutate()}
          >
            Refresh matrix
          </button>
        </div>
      </div>
      {error && (
        <Problem
          error={error}
          heading={
            data
              ? 'Refresh failed. Showing the last received snapshot.'
              : 'Processing matrix unavailable'
          }
        />
      )}
      {!data && !error && <Loading>Loading processing counts…</Loading>}
      {data && (
        <>
          <div className="ops-summary">
            <p>
              <strong>{data.summary.attention}</strong> documents need attention{' '}
              <span>(failed or flagged for review)</span>
            </p>
            <p className="mini">
              {!running
                ? 'Automatic updates paused'
                : error
                  ? 'Refresh not confirmed'
                  : 'Automatic updates enabled'}{' '}
              · Snapshot: <Time value={data.as_of} />
            </p>
          </div>
          <div className="ops-scroll" role="region" aria-label="Scrollable format counts" tabIndex={0}>
            <table className="ops-table">
              <caption>Documents by format and processing status</caption>
              <thead>
                <tr>
                  <th scope="col">Format</th>
                  {columns.map((k) => (
                    <th key={k} scope="col">
                      {titleCase(k)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.formats.map((row) => (
                  <tr key={row.format}>
                    <th scope="row">{row.format.toUpperCase()}</th>
                    {columns.map((k) => (
                      <td key={k}>{row[k]}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <th scope="row">All formats</th>
                  {columns.map((k) => (
                    <td key={k}>{data.summary[k]}</td>
                  ))}
                </tr>
              </tfoot>
            </table>
          </div>
          <div className="ops-jobs">
            <h3>Active work</h3>
            <p>
              Candidate rechecks are separate from document counts:{' '}
              {statuses.map((s) => `${data.rechecks[s]} ${s}`).join(' · ')}.
            </p>
            {!data.active_total ? (
              <p>No work is queued or processing in this snapshot.</p>
            ) : (
              <>
                <p className="mini">
                  Showing {data.active_jobs.length} of {data.active_total} active jobs. Processing jobs
                  are listed first.
                </p>
                <ul className="ops-job-list">
                  {data.active_jobs.map((job) => (
                    <li key={job.run_id ?? job.document_id}>
                      <div className="ops-job-head">
                        <Link href={detailHref(job.document_id)}>
                          <bdi>{job.filename}</bdi>
                        </Link>
                        <Badge value={job.status} />
                      </div>
                      <p>
                        {job.kind === 'recheck'
                          ? 'Candidate recheck'
                          : job.kind === 'retry'
                            ? 'Document retry'
                            : 'Document'}{' '}
                        · {titleCase(job.stage)} · Attempt {job.attempts}
                      </p>
                      <p>
                        {job.pages_done} pages / blocks {job.kind === 'recheck' ? 'read' : 'saved'}
                      </p>
                      {job.lease_expired && (
                        <p className="ops-warning">Worker lease expired; awaiting recovery.</p>
                      )}
                      <details>
                        <summary>Recorded stages</summary>
                        {job.timeline.length ? (
                          <ol className="ops-timeline">
                            {job.timeline.map((event, i) => (
                              <li key={`${event.at}-${i}`}>
                                <Time value={event.at} /> · {titleCase(event.stage)}
                              </li>
                            ))}
                          </ol>
                        ) : (
                          <p>No stage events recorded.</p>
                        )}
                      </details>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        </>
      )}
    </section>
  );
}
