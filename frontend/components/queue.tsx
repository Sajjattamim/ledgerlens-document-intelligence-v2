'use client';
import { useState } from 'react';
import Link from 'next/link';
import useSWR from 'swr';
import {
  ArrowUpRight,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  RefreshCw,
  SlidersHorizontal,
} from 'lucide-react';
import { API } from '@/lib/api';
import { bytes, datetime, detailHref, titleCase } from '@/lib/display';
import { statuses, type Doc, type Queue, type Status } from '@/lib/types';
import { Badge, Empty, Loading, Pager, Problem } from './ui';

const LIMIT = 20;
export function Format({ format }: { format: string }) {
  const Icon = ['csv', 'xlsx', 'xls'].includes(format)
    ? FileSpreadsheet
    : ['png', 'jpg', 'tiff'].includes(format)
      ? ImageIcon
      : FileText;
  return (
    <span className={`format-icon ${Icon === FileSpreadsheet ? 'sheet' : ''}`}>
      <Icon size={20} />
    </span>
  );
}
function DocLine({ doc }: { doc: Doc }) {
  return (
    <tr>
      <td data-label="Document">
        <div className="doc-title">
          <Format format={doc.format} />
          <div>
            <Link className="doc-link" href={detailHref(doc.id)}>
              {doc.filename}
            </Link>
            <div className="subline">
              {doc.format.toUpperCase()} <span>·</span> {bytes(doc.bytes)}
            </div>
          </div>
        </div>
      </td>
      <td data-label="Processing">
        <Badge value={doc.status} />
        <div className="subline">
          {doc.stage !== doc.status && `${titleCase(doc.stage)} · `}
          {doc.pages_done} pages / blocks
        </div>
      </td>
      <td data-label="Review">
        {doc.needs_review ? (
          <Badge value="needs_review">Needs review</Badge>
        ) : doc.status === 'completed' ? (
          <span className="quiet">No flags</span>
        ) : (
          <span className="quiet">Not assessed</span>
        )}
      </td>
      <td data-label="Received">
        <time dateTime={doc.created_at}>{datetime(doc.created_at)}</time>
      </td>
      <td className="open-cell">
        <Link className="iconbtn" href={detailHref(doc.id)} aria-label={`Open record ${doc.filename}`}>
          <ArrowUpRight />
        </Link>
      </td>
    </tr>
  );
}
export function DocumentQueue({ review = false }: { review?: boolean }) {
  const [offset, setOffset] = useState(0);
  const [status, setStatus] = useState<Status | ''>('');
  const params = new URLSearchParams({ limit: String(LIMIT), offset: String(offset) });
  if (review) params.set('review', 'true');
  if (status) params.set('status', status);
  const { data, error, mutate, isValidating } = useSWR<Queue>(`${API}/documents?${params}`, {
    refreshInterval: (q) => (q && (q.summary.queued || q.summary.processing) ? 2500 : 15000),
  });
  const s = data?.summary;
  const metrics = [
    ['Total documents', s?.total, 'Intake register', 'total'],
    [
      'In progress',
      s && s.queued + s.processing,
      s ? `${s.queued} queued · ${s.processing} processing` : 'Queued + processing',
      'processing',
    ],
    ['Completed', s?.completed, 'Processing finished', 'completed'],
    ['Needs review', s?.needs_review, 'Validation flags', 'needs_review'],
    ['Failed', s?.failed, 'Eligible for retry', 'failed'],
  ] as const;
  return (
    <>
      {!review && (
        <section className="metrics" aria-label="Workspace counts">
          {metrics.map(([label, n, caption, key]) => (
            <div className={`metric m-${key}`} key={key}>
              <span className="metric-label">
                <i />
                {label}
              </span>
              <strong data-testid={key === 'total' ? 'total-documents' : undefined}>{n ?? '—'}</strong>
              <small>{caption}</small>
            </div>
          ))}
        </section>
      )}
      <section className="panel" aria-label={review ? 'Flagged documents' : 'Intake register'}>
        <div className="panel-head">
          <div>
            <div className="eyebrow">{review ? 'Exceptions' : 'Intake register'}</div>
            <h2>{review ? 'Flagged documents' : 'All documents'}</h2>
          </div>
          <button
            className="btn small"
            aria-label="Refresh documents"
            onClick={() => void mutate()}
            disabled={isValidating}
          >
            <RefreshCw className={isValidating ? 'spin' : ''} size={15} />
            Refresh
          </button>
        </div>
        <div className="queue-toolbar">
          <label>
            <SlidersHorizontal size={15} />
            <span>Processing status</span>
            <select
              value={status}
              onChange={(e) => {
                setStatus(e.target.value as Status | '');
                setOffset(0);
              }}
            >
              <option value="">All statuses</option>
              {statuses.map((st) => (
                <option key={st} value={st}>
                  {titleCase(st)}
                </option>
              ))}
            </select>
          </label>
          <small>{error && data ? 'Showing last received data' : 'Newest first'}</small>
        </div>
        {error && (
          <Problem error={error} retry={() => mutate()} heading="Could not refresh the register" />
        )}
        {!data && !error && <Loading>Loading document register…</Loading>}
        {data && (
          <>
            {data.documents.length ? (
              <div className="table-wrap">
                <table className="docs-table">
                  <thead>
                    <tr>
                      <th>Document</th>
                      <th>Processing</th>
                      <th>Review</th>
                      <th>Received</th>
                      <th>
                        <span className="sr-only">Open</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.documents.map((d) => (
                      <DocLine key={d.id} doc={d} />
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty
                title={
                  status
                    ? 'No documents with this status'
                    : review
                      ? 'Nothing flagged for review'
                      : 'No documents yet'
                }
              >
                {status
                  ? 'Select another processing status to see more records.'
                  : review
                    ? 'Documents that need a financial review appear here after processing.'
                    : 'Upload an invoice, statement or register to start the first record.'}
              </Empty>
            )}
            <Pager offset={offset} total={data.total} limit={LIMIT} change={setOffset} />
          </>
        )}
      </section>
      <p className="register-note">
        <span className="stitch" />
        Counts are reported by the workspace API. Processing and review are tracked separately.
      </p>
    </>
  );
}
