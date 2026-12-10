'use client';
import { useState } from 'react';
import Link from 'next/link';
import useSWR, { useSWRConfig } from 'swr';
import { ArrowLeft, RotateCw } from 'lucide-react';
import { API, documentUrl, request } from '@/lib/api';
import { bytes, datetime, titleCase } from '@/lib/display';
import type { Doc, DocumentDetail, Invoice } from '@/lib/types';
import { Badge, Empty, Heading, Loading, Problem } from './ui';
import { Source, type Citation } from './source';
import { InvoicePanel } from './invoice';
import { ResubmitAction } from '@/components/resubmit';

export function DocumentView({
  id,
  startPage,
  startInvoice,
}: {
  id: string;
  startPage?: number;
  startInvoice?: string;
}) {
  const {
    data: doc,
    error,
    mutate,
  } = useSWR<DocumentDetail>(documentUrl(id), {
    refreshInterval: (d) => (d && ['processing', 'queued'].includes(d.status) ? 2000 : 0),
  });
  const [selectedInvoice, setInvoice] = useState(startInvoice),
    [requestedPage, setPage] = useState(startPage);
  const [citation, setCitation] = useState<Citation | null>(null),
    [view, setView] = useState<'preview' | 'text'>(startPage ? 'text' : 'preview');
  const [retrying, setRetrying] = useState(false),
    [retryError, setRetryError] = useState<Error | null>(null);
  const { mutate: invalidate } = useSWRConfig();
  const queueChanged = () =>
    void invalidate((k) => typeof k === 'string' && k.startsWith(`${API}/documents?`));
  const invoice =
    doc?.invoices.find((i) => i.id === selectedInvoice) ??
    (startPage
      ? doc?.invoices.find((i) => i.first_page <= startPage && i.last_page >= startPage)
      : undefined) ??
    doc?.invoices[0];
  const number =
    doc?.pages.find((p) => p.number === requestedPage)?.number ??
    doc?.pages.find((p) => p.number === invoice?.first_page)?.number ??
    doc?.pages[0]?.number ??
    1;
  function cite(c: Citation) {
    setPage(c.proof.page);
    setCitation(c);
    setView('text');
    if (window.matchMedia('(max-width: 1080px)').matches)
      document.getElementById('source-evidence')?.focus();
  }
  function saved(i: Invoice) {
    void mutate(
      (d) => (d ? { ...d, invoices: d.invoices.map((old) => (old.id === i.id ? i : old)) } : d),
      { revalidate: true },
    );
    queueChanged();
  }
  async function retry() {
    if (!doc || doc.status !== 'failed' || retrying) return;
    setRetrying(true);
    setRetryError(null);
    try {
      await request<Doc>(`${documentUrl(id)}/reprocess`, { method: 'POST' });
      await mutate();
      queueChanged();
    } catch (e) {
      setRetryError(e as Error);
      void mutate();
    } finally {
      setRetrying(false);
    }
  }
  return (
    <>
      <Link className="back" href="/dashboard">
        <ArrowLeft size={15} />
        Back to documents
      </Link>
      {!doc && <Heading kicker="Evidence desk" title="Document review" />}
      {error && <Problem error={error} retry={() => mutate()} heading="Document request unsuccessful" />}
      {!doc && !error && <Loading>Loading document…</Loading>}
      {doc && (
        <>
          <Heading kicker="Evidence desk" title={doc.filename}>
            <span className="mono">{doc.format.toUpperCase()}</span> · {bytes(doc.bytes)} · Received{' '}
            {datetime(doc.created_at)}
          </Heading>
          <div className="record-strip">
            <div>
              <span className="table-label">Processing</span>
              <Badge value={doc.status} />
            </div>
            <div>
              <span className="table-label">Current stage</span>
              <strong>{titleCase(doc.stage)}</strong>
            </div>
            <div>
              <span className="table-label">Pages / blocks saved</span>
              <strong>{doc.pages_done}</strong>
            </div>
            <div>
              <span className="table-label">Invoices</span>
              <strong>{doc.invoice_count}</strong>
            </div>
            <div>
              <span className="table-label">Review</span>
              {doc.needs_review ? (
                <Badge value="needs_review">Needs review</Badge>
              ) : (
                <strong>{doc.status === 'completed' ? 'No flags' : 'Not assessed'}</strong>
              )}
            </div>
          </div>
          {doc.status === 'failed' && (
            <div className="failure">
              <div role="alert">
                <strong>Processing failed</strong>
                <p>{doc.error || 'The API reported failure without an error description.'}</p>
                <p>Retry asks the worker to process this source file again.</p>
              </div>
              <button className="btn" disabled={retrying} onClick={retry}>
                <RotateCw size={15} />
                {retrying ? 'Requesting retry…' : 'Retry processing'}
              </button>
            </div>
          )}
          {retryError && <Problem error={retryError} heading="Retry not confirmed" />}
          {doc.invoices.length > 1 && (
            <div className="invoice-select">
              <label className="field">
                Invoice record
                <select
                  value={invoice?.id ?? ''}
                  onChange={(e) => {
                    setInvoice(e.target.value);
                    setCitation(null);
                    setPage(doc.invoices.find((i) => i.id === e.target.value)?.first_page);
                  }}
                >
                  {doc.invoices.map((i, index) => (
                    <option key={i.id} value={i.id}>
                      {index + 1}. {i.fields.invoice_number || 'Unnumbered invoice'} ·{' '}
                      {i.fields.supplier_name || 'Unknown supplier'} · pp. {i.first_page}–{i.last_page}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}
          <div className="review-grid">
            <Source
              id={id}
              pages={doc.pages}
              number={number}
              select={(n) => {
                setPage(n);
                setCitation(null);
              }}
              citation={citation}
              view={view}
              changeView={setView}
            />
            {invoice ? (
              <InvoicePanel key={invoice.id} invoice={invoice} saved={saved} cite={cite} />
            ) : (
              <section className="panel">
                <Empty
                  title={
                    doc.status === 'completed'
                      ? 'No invoice records extracted'
                      : 'No invoice records available'
                  }
                >
                  Only records returned by the worker can be inspected or corrected.
                </Empty>
              </section>
            )}
          </div>
          <section className="panel history-panel" aria-label="Processing history">
            <div className="panel-head">
              <div>
                <div className="eyebrow">Job ledger</div>
                <h2>Processing history</h2>
              </div>
              <span className="mini">
                {doc.attempts} worker attempt{doc.attempts === 1 ? '' : 's'}
              </span>
            </div>
            {doc.events.length ? (
              <ol className="timeline">
                {doc.events.map((e, idx) => (
                  <li key={`${e.at}-${idx}`}>
                    <time dateTime={e.at}>{datetime(e.at)}</time>
                    <strong>{titleCase(e.stage)}</strong>
                    <span>{e.message}</span>
                  </li>
                ))}
              </ol>
            ) : (
              <Empty title="No events recorded">
                Processing events will appear here when the API records them.
              </Empty>
            )}
          </section>
          {doc.status === 'completed' && (
            <section className="panel" aria-labelledby="resubmit-heading">
              <div className="panel-head">
                <div>
                  <h2 id="resubmit-heading">Run extraction again</h2>
                  <p>
                    Request another reading of this source file. To correct a single value, edit the
                    invoice and record the reason instead.
                  </p>
                </div>
                <ResubmitAction documentId={doc.id} status={doc.status} needsReview={doc.needs_review} />
              </div>
            </section>
          )}
        </>
      )}
    </>
  );
}
