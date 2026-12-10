'use client';
import { useState } from 'react';
import Link from 'next/link';
import useSWR from 'swr';
import { GitCompareArrows, ArrowLeftRight } from 'lucide-react';
import { API, documentUrl, invoiceUrl, sendJSON } from '@/lib/api';
import { datetime, detailHref, label } from '@/lib/display';
import type { Comparison, DocumentDetail, Queue } from '@/lib/types';
import { Badge, Empty, Heading, Loading, Missing, Pager, Problem } from './ui';

type Pick = { doc: string; invoice: string; filename?: string; suggestedFor?: string };
type Candidate = {
  document_id: string;
  invoice_id: string;
  filename: string;
  first_page: number;
  version: number;
  invoice_number: string | null;
  supplier_name: string | null;
  invoice_date: string | null;
  currency: string | null;
  total: string | null;
  basis: 'identity' | 'supporting';
  signals: string[];
};
type Suggestions = {
  status: 'suggested' | 'ambiguous' | 'missing' | 'partial';
  candidates: Candidate[];
  has_more: boolean;
  scan_limited: boolean;
};
type Saved = Comparison & {
  id: string;
  left_id: string;
  right_id: string;
  left_version: number;
  right_version: number;
  actor: string;
  at: string;
};
const blank = { doc: '', invoice: '' };
function Counterparts({
  invoice,
  selected,
  busy,
  choose,
}: {
  invoice: string;
  selected: string;
  busy: boolean;
  choose: (c: Candidate) => void;
}) {
  const { data, error, mutate } = useSWR<Suggestions>(
    invoice ? `${invoiceUrl(invoice)}/counterparts` : null,
  );
  const states = {
    suggested: 'Possible counterpart',
    ambiguous: 'Ambiguous counterparts (VAL-013)',
    missing: 'No counterpart suggested (VAL-012)',
    partial: 'Counterpart search incomplete',
  };
  return (
    <section className="panel-body" aria-label="Counterpart suggestions">
      <h3>Counterpart suggestions</h3>
      {!invoice ? (
        <p>Select a left invoice to look for other sources, or choose both sides manually.</p>
      ) : (
        <>
          {error ? (
            <Problem error={error} heading="Suggestions unavailable" retry={() => mutate()} />
          ) : !data ? (
            <Loading>Looking for other sources…</Loading>
          ) : (
            <>
              <p role="status">
                <strong>{states[data.status]}</strong>
              </p>
              {data.status === 'ambiguous' && (
                <p>
                  More than one invoice could be the counterpart. Review the sources before choosing.
                </p>
              )}
              {data.scan_limited && (
                <p>Only part of the fallback search was checked. Other counterparts may exist.</p>
              )}
              {data.has_more && (
                <p>
                  Showing the first {data.candidates.length} candidates. More candidates are available
                  through manual selection.
                </p>
              )}
              {data.candidates.length > 0 && (
                <ul className="stack">
                  {data.candidates.map((c) => (
                    <li key={c.invoice_id} className="picker" style={{ overflowWrap: 'anywhere' }}>
                      <strong>{c.filename}</strong> · p. {c.first_page} · revision {c.version}
                      <p>
                        {c.invoice_number || 'Unnumbered'} · {c.supplier_name || 'Unknown supplier'} ·{' '}
                        {c.invoice_date || 'Date not provided'} · {c.currency || 'Currency not provided'}{' '}
                        {c.total ?? <Missing />}
                      </p>
                      <p className="mini">
                        {c.basis === 'identity' ? 'Same invoice identity' : 'Supporting clues'}:{' '}
                        {c.signals
                          .map((s) => (s === 'similar_supplier' ? 'Similar supplier name' : label(s)))
                          .join(', ')}
                      </p>
                      <div className="row-actions">
                        <Link
                          href={`${detailHref(c.document_id)}?invoice=${encodeURIComponent(c.invoice_id)}&page=${c.first_page}`}
                        >
                          Inspect candidate source
                        </Link>
                        <button
                          type="button"
                          className="btn small"
                          disabled={busy || selected === c.invoice_id}
                          onClick={() => choose(c)}
                        >
                          {selected === c.invoice_id
                            ? 'Selected as right invoice'
                            : 'Use as right invoice'}
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
          <p className="mini">
            You can always choose the right source manually. Only Compare invoices saves a comparison;
            neither invoice is changed.
          </p>
        </>
      )}
    </section>
  );
}
function Picker({
  side,
  value,
  change,
  disabled,
}: {
  side: 'Left' | 'Right';
  value: Pick;
  change: (p: Pick) => void;
  disabled: boolean;
}) {
  const [offset, setOffset] = useState(0);
  const limit = 50;
  const q = useSWR<Queue>(`${API}/documents?status=completed&limit=${limit}&offset=${offset}`);
  const d = useSWR<DocumentDetail>(value.doc ? documentUrl(value.doc) : null);
  function shift(n: number) {
    setOffset(n);
    change(blank);
  }
  const field = d.data?.invoices.find((i) => i.id === value.invoice);
  return (
    <fieldset className="picker" disabled={disabled}>
      <legend>
        {side === 'Left' ? 'A' : 'B'} / {side} source
      </legend>
      <label className="field">
        {side} document
        <select value={value.doc} onChange={(e) => change({ doc: e.target.value, invoice: '' })}>
          <option value="">Choose a processed document</option>
          {value.doc && !q.data?.documents.some((doc) => doc.id === value.doc) && (
            <option value={value.doc}>
              {value.filename ?? d.data?.filename ?? 'Selected document'}
            </option>
          )}
          {q.data?.documents.map((doc) => (
            <option key={doc.id} disabled={!doc.invoice_count} value={doc.id}>
              {doc.filename} · {doc.invoice_count} invoice{doc.invoice_count === 1 ? '' : 's'}
            </option>
          ))}
        </select>
      </label>
      {q.error && <Problem error={q.error} retry={() => q.mutate()} />}{' '}
      {!q.data && !q.error && <Loading>Loading documents…</Loading>}
      {q.data && q.data.total > limit && (
        <Pager
          offset={offset}
          total={q.data.total}
          limit={limit}
          change={shift}
          noun={`${side.toLowerCase()} sources`}
        />
      )}
      <label className="field">
        {side} invoice
        <select
          value={value.invoice}
          disabled={!d.data?.invoices.length}
          onChange={(e) => change({ doc: value.doc, filename: value.filename, invoice: e.target.value })}
        >
          <option value="">{value.doc ? 'Choose an invoice' : 'Choose a document first'}</option>
          {d.data?.invoices.map((i, idx) => (
            <option value={i.id} key={i.id}>
              {idx + 1}. {i.fields.invoice_number || 'Unnumbered'} ·{' '}
              {i.fields.supplier_name || 'Unknown supplier'} · p. {i.first_page}
            </option>
          ))}
        </select>
      </label>
      {d.error && <Problem error={d.error} retry={() => d.mutate()} />}{' '}
      {field && (
        <div className="pick-facts">
          <div>
            <span>Currency</span>
            <b>{field.fields.currency ?? <Missing />}</b>
          </div>
          <div>
            <span>Invoice total</span>
            <b>{field.fields.total ?? <Missing />}</b>
          </div>
          <Link href={`${detailHref(value.doc)}?invoice=${encodeURIComponent(field.id)}`}>
            Inspect source
          </Link>
        </div>
      )}
    </fieldset>
  );
}
export function CompareView({ initial }: { initial?: string }) {
  const [left, setLeft] = useState<Pick>(blank),
    [right, setRight] = useState<Pick>(blank),
    [busy, setBusy] = useState(false),
    [error, setError] = useState<Error | null>(null);
  const [result, setResult] = useState<(Comparison & { id: string }) | null>(null),
    [savedId, setSavedId] = useState(initial ?? '');
  const saved = useSWR<Saved>(savedId ? `${API}/reconciliation/${encodeURIComponent(savedId)}` : null);
  const shown = saved.data || result;
  function clearResult() {
    setResult(null);
    setSavedId('');
    setError(null);
  }
  const same = !!left.invoice && left.invoice === right.invoice,
    ready = !!left.invoice && !!right.invoice && !same && !busy;
  async function compare() {
    if (!ready) return;
    clearResult();
    setBusy(true);
    try {
      const response = await sendJSON<Comparison & { id: string }>(`${API}/reconciliation`, 'POST', {
        left_id: left.invoice,
        right_id: right.invoice,
      });
      setResult(response);
      setSavedId(response.id);
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Heading kicker="Financial control" title="Reconciliation">
        Compare two invoice revisions field by field without changing either source.
      </Heading>
      <section className="panel">
        <div className="panel-head">
          <div>
            <div className="eyebrow">Pair selection</div>
            <h2>Choose two invoices</h2>
          </div>
          <ArrowLeftRight size={19} />
        </div>
        <div className="pick-grid">
          <Picker
            side="Left"
            disabled={busy}
            value={left}
            change={(p) => {
              if (right.suggestedFor && right.suggestedFor !== p.invoice) setRight(blank);
              setLeft(p);
              clearResult();
            }}
          />
          <Picker
            side="Right"
            disabled={busy}
            value={right}
            change={(p) => {
              setRight(p);
              clearResult();
            }}
          />
        </div>
        <Counterparts
          key={left.invoice}
          invoice={left.invoice}
          selected={right.invoice}
          busy={busy}
          choose={(c) => {
            setRight({
              doc: c.document_id,
              invoice: c.invoice_id,
              filename: c.filename,
              suggestedFor: left.invoice,
            });
            clearResult();
          }}
        />
        <div className="compare-foot">
          <span className="mini">
            {same
              ? 'Choose two different invoice records.'
              : 'Amounts are compared only in their reported currencies.'}
          </span>
          <button className="btn primary" disabled={!ready} onClick={compare}>
            <GitCompareArrows size={17} />
            {busy ? 'Comparing…' : 'Compare invoices'}
          </button>
        </div>
        {error && <Problem error={error} heading="Comparison unsuccessful" />}
      </section>
      <section className="panel" aria-label="Comparison result">
        <div className="panel-head">
          <div>
            <div className="eyebrow">Comparison ledger</div>
            <h2>{shown ? 'Comparison result' : 'Field comparison'}</h2>
          </div>
          {shown && <Badge value={shown.status} />}
        </div>
        {saved.error && (
          <Problem
            error={saved.error}
            retry={() => saved.mutate()}
            heading="Could not read saved comparison"
          />
        )}
        {!shown && (busy || (savedId && !saved.error)) && <Loading>Loading comparison…</Loading>}
        {!shown && !busy && !savedId && (
          <Empty title="No comparison selected">
            Choose a document and invoice on each side, then compare their recorded values.
          </Empty>
        )}
        {shown && (
          <>
            {saved.data && (
              <div className="result-caption">
                Left revision {saved.data.left_version} · Right revision {saved.data.right_version} ·{' '}
                {saved.data.actor} · {datetime(saved.data.at)} ·{' '}
                <Link href={`/reconciliation?result=${encodeURIComponent(saved.data.id)}`}>
                  Saved comparison
                </Link>
              </div>
            )}
            <div className="table-wrap">
              <table className="comparison-table">
                <thead>
                  <tr>
                    <th>Field</th>
                    <th>Left value</th>
                    <th>Right value</th>
                    <th>Result</th>
                    <th>Delta (R − L)</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.rows.map((row) => (
                    <tr key={row.field} data-field={row.field}>
                      <th scope="row">{label(row.field)}</th>
                      <td data-label="Left value">{row.left ?? <Missing />}</td>
                      <td data-label="Right value">{row.right ?? <Missing />}</td>
                      <td data-label="Result">
                        <Badge value={row.status === 'missing' ? 'missing_value' : row.status}>
                          {label(row.status)}
                        </Badge>
                      </td>
                      <td data-label="Delta (R − L)" className="mono">
                        {row.delta ?? <span title="No numeric delta reported">—</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>
    </>
  );
}
