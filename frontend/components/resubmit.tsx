'use client';

import { useRef, useState } from 'react';
import useSWR, { useSWRConfig } from 'swr';
import { API, ApiError, documentUrl, request } from '@/lib/api';
import { datetime, titleCase } from '@/lib/display';
import { useInteractive } from '@/lib/interactive';
import type { Status } from '@/lib/types';
import { Badge, Dialog, Loading, Pager, Problem } from './ui';
import { CandidateReading, type CandidateResult } from './resubmit-candidate';
import '@/app/operations.css';

interface Props {
  documentId: string;
  status: string;
  needsReview: boolean;
}
interface Run {
  id: string;
  kind: 'retry' | 'recheck';
  status: Status;
  stage: string;
  actor: string;
  reason: string;
  created_at: string;
  attempts: number;
  pages_done: number;
  error: string | null;
}
interface History {
  current: { status: Status };
  active_run_id: string | null;
  runs: Run[];
  total: number;
  selected: Run | null;
  result: CandidateResult | null;
}
interface Receipt {
  document_id: string;
  kind: Run['kind'];
  run_id: string;
  status: Status;
}
const limit = 5;

function ResubmitDialog({
  documentId,
  needsReview,
  close,
}: Pick<Props, 'documentId' | 'needsReview'> & { close: () => void }) {
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState('');
  const [recordOffset, setRecordOffset] = useState(0);
  const submitting = useRef(false);
  const attempt = useRef<{ key: string; reason: string } | null>(null);
  const { mutate: invalidate } = useSWRConfig();
  const base = documentUrl(documentId);
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
    record_offset: String(recordOffset),
  });
  if (selected) params.set('run_id', selected);
  const {
    data,
    error: readError,
    mutate,
  } = useSWR<History>(`${base}/runs?${params}`, request, {
    refreshInterval: (d) =>
      d?.active_run_id || d?.current.status === 'queued' || d?.current.status === 'processing'
        ? 2500
        : 0,
  });
  const run = data?.selected;
  const status = data?.current.status;
  const allowed =
    (status === 'completed' || status === 'failed') && !data?.active_run_id && !readError && !receipt;

  async function submit() {
    const why = reason.trim();
    if (submitting.current || !allowed || why.length < 3) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      // Preserve the key across an ambiguous network failure; never retry a write automatically.
      if (attempt.current?.reason !== why) attempt.current = { key: crypto.randomUUID(), reason: why };
      const saved = await request<Receipt>(`${base}/resubmit`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Idempotency-Key': attempt.current.key,
          'X-Expected-Status': status!,
        },
        body: JSON.stringify({ reason: why }),
      });
      setReceipt(saved);
      setReason('');
      setOffset(0);
      setRecordOffset(0);
      setSelected(saved.run_id);
      void invalidate(
        (k) =>
          typeof k === 'string' &&
          (k === base ||
            k === `${API}/operations/matrix` ||
            k.startsWith(`${API}/documents?`) ||
            k.startsWith(`${base}/runs?`)),
      );
    } catch (e) {
      setError(e as Error);
      void mutate(); // A missing receipt does not prove the write failed.
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  function selectRun(id: string) {
    setSelected(id);
    setRecordOffset(0);
  }
  return (
    <Dialog title="Resubmit for processing" close={close} busy={busy}>
      <p className="description">
        A candidate reading does not replace current invoices, saved comparisons or corrections. A retry
        of a failed document resumes from saved pages.
      </p>
      {needsReview && <p className="mini">Resubmitting does not clear review flags.</p>}
      {readError && (
        <Problem
          heading={data ? 'Run history may be out of date' : 'Run history unavailable'}
          error={readError}
          retry={() => mutate()}
        />
      )}
      {!data && !readError && <Loading>Checking document status and prior runs…</Loading>}
      {receipt && (
        <p role="status">
          Request recorded. Run ID: <code>{receipt.run_id}</code>
        </p>
      )}
      {data && (
        <>
          {allowed && (
            <form
              className="ops-submit-form"
              onSubmit={(e) => {
                e.preventDefault();
                void submit();
              }}
            >
              <label className="field">
                Reason for resubmission
                <input
                  required
                  minLength={3}
                  maxLength={400}
                  value={reason}
                  disabled={busy}
                  onChange={(e) => setReason(e.target.value)}
                />
              </label>
              <button className="btn primary" disabled={busy || reason.trim().length < 3}>
                {busy ? 'Submitting…' : status === 'failed' ? 'Queue retry' : 'Queue candidate reading'}
              </button>
            </form>
          )}
          {(data.active_run_id || status === 'processing' || status === 'queued') && (
            <p className="mini">Processing is pending. A second request cannot be queued now.</p>
          )}
          {error && (
            <Problem
              error={error}
              heading={
                error instanceof ApiError && error.status === 409
                  ? 'Request conflicts with current state'
                  : 'Resubmission not confirmed'
              }
            />
          )}
          <div className="ops-run-history">
            <h3>Resubmission history</h3>
            {!data.total ? (
              <p>No resubmissions recorded.</p>
            ) : (
              <>
                {data.runs.length > 1 && (
                  <label className="field">
                    Run to inspect
                    <select
                      value={selected || data.runs[0].id}
                      onChange={(e) => selectRun(e.target.value)}
                    >
                      {data.runs.map((r) => (
                        <option key={r.id} value={r.id}>
                          {datetime(r.created_at)} · {titleCase(r.kind)} · {r.id.slice(0, 8)}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {run && (
                  <article className="ops-run-card">
                    <div className="ops-job-head">
                      <strong>{run.kind === 'retry' ? 'Document retry' : 'Candidate recheck'}</strong>
                      <Badge value={run.status} />
                    </div>
                    <p>
                      <bdi>{run.reason}</bdi>
                    </p>
                    <p className="mini">
                      Requested by <bdi>{run.actor}</bdi> ·{' '}
                      <time dateTime={run.created_at}>{datetime(run.created_at)}</time>
                    </p>
                    <p>
                      {titleCase(run.stage)} · Attempt {run.attempts} · {run.pages_done} pages / blocks{' '}
                      {run.kind === 'retry' ? 'saved' : 'read'}
                    </p>
                    {run.error && <p className="ops-warning">{run.error}</p>}
                  </article>
                )}
                {data.result && <CandidateReading result={data.result} change={setRecordOffset} />}
                {data.total > limit && (
                  <Pager
                    limit={limit}
                    offset={offset}
                    total={data.total}
                    change={(n) => {
                      setOffset(n);
                      selectRun('');
                    }}
                    noun="runs"
                  />
                )}
              </>
            )}
          </div>
        </>
      )}
    </Dialog>
  );
}

export function ResubmitAction({ documentId, status, needsReview }: Props) {
  const ready = useInteractive();
  const [opened, setOpened] = useState<string | null>(null);
  return (
    <>
      <button
        className="btn"
        type="button"
        disabled={!ready || !['completed', 'failed'].includes(status)}
        onClick={() => setOpened(documentId)}
      >
        Resubmit for processing
      </button>
      {opened === documentId && (
        <ResubmitDialog
          key={documentId}
          documentId={documentId}
          needsReview={needsReview}
          close={() => setOpened(null)}
        />
      )}
    </>
  );
}
