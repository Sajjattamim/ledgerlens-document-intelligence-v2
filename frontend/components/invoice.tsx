'use client';
import useSWR from 'swr';
import { useState } from 'react';
import { Braces, CircleAlert, ExternalLink, LocateFixed, Pencil, ShieldCheck } from 'lucide-react';
import { invoiceUrl } from '@/lib/api';
import { datetime, label, titleCase } from '@/lib/display';
import { fieldLabels, type Field, type Invoice, type Proof } from '@/lib/types';
import { Correction } from './correction';
import { Empty, Loading, Missing, Problem } from './ui';
import type { Citation } from './source';

const keys = Object.keys(fieldLabels) as Field[];
const itemKeys = ['description', 'quantity', 'unit_price', 'amount', 'currency'];
export function InvoicePanel({
  invoice,
  cite,
  saved,
}: {
  invoice: Invoice;
  cite: (c: Citation) => void;
  saved: (i: Invoice) => void;
}) {
  const [tab, setTab] = useState('Invoice fields'),
    [editing, setEditing] = useState(false),
    [notice, setNotice] = useState('');
  const { data: full, error, mutate } = useSWR<Invoice>(invoiceUrl(invoice.id));
  const current = full && full.version >= invoice.version ? full : invoice;
  const tabs = ['Invoice fields', 'Line items', 'Revision history', 'JSON'];
  function commit(i: Invoice) {
    void mutate(i, { revalidate: false });
    saved(i);
    setNotice(`Revision ${i.version} saved and revalidated.`);
  }
  const portal = current.payment_portal;
  return (
    <div className="stack">
      <section className="panel invoice-panel" aria-label="Invoice record">
        <div className="panel-head">
          <div>
            <div className="eyebrow">Extracted record</div>
            <h2>{current.fields.invoice_number || 'Unnumbered invoice'}</h2>
            <p>
              Revision {current.version} · {current.method} ·{' '}
              {current.first_page === current.last_page
                ? `Page ${current.first_page}`
                : `Pages ${current.first_page}–${current.last_page}`}
            </p>
          </div>
          <button className="btn small" onClick={() => setEditing(true)}>
            <Pencil size={14} />
            Edit invoice
          </button>
        </div>
        {notice && (
          <p role="status" className="confirmation">
            {notice}
          </p>
        )}
        {error && <Problem error={error} retry={() => mutate()} heading="Could not refresh invoice" />}
        <div className="switcher" aria-label="Invoice views">
          {tabs.map((t) => (
            <button key={t} className="tabbtn" aria-pressed={tab === t} onClick={() => setTab(t)}>
              {t}
            </button>
          ))}
        </div>
        {tab === 'Invoice fields' && (
          <>
            <dl className="field-list">
              {keys.map((k) => {
                const value = current.fields[k],
                  original = current.original_fields?.[k],
                  proof = current.evidence[k];
                return (
                  <div key={k} className={k === 'total' ? 'total-field' : ''}>
                    <dt>{fieldLabels[k]}</dt>
                    <dd>
                      {value == null ? (
                        <Missing />
                      ) : (
                        <span
                          className={
                            ['subtotal', 'total', 'tax', 'currency', 'invoice_number'].includes(k)
                              ? 'mono'
                              : ''
                          }
                        >
                          {value}
                        </span>
                      )}
                      {original !== undefined && original !== value && (
                        <small>Original: {original ?? 'Not provided'}</small>
                      )}
                    </dd>
                    <span>
                      {proof && (
                        <button
                          className="cite-btn"
                          type="button"
                          onClick={() => cite({ label: fieldLabels[k], proof })}
                          title={`Show source: page ${proof.page}`}
                          aria-label={`Show evidence for ${fieldLabels[k]}`}
                        >
                          <LocateFixed size={14} />
                          <span>{proof.cell || `p. ${proof.page}`}</span>
                        </button>
                      )}
                    </span>
                  </div>
                );
              })}
            </dl>
            <div className="checks">
              <h3>
                {current.issues.length ? <CircleAlert size={17} /> : <ShieldCheck size={17} />}Validation{' '}
                <span>{current.issues.length}</span>
              </h3>
              {current.issues.length ? (
                <ul>
                  {current.issues.map((issue, i) => (
                    <li key={`${issue.code}-${i}`}>
                      <span className="issue-key">
                        {titleCase(issue.code)}
                        {issue.field ? ` · ${label(issue.field)}` : ''}
                      </span>
                      {issue.message}
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No validation issues reported for this revision.</p>
              )}
            </div>
          </>
        )}
        {tab === 'Line items' &&
          (current.line_items.length ? (
            <ol className="line-items">
              {current.line_items.map((item, i) => (
                <li key={i}>
                  <div className="table-label">Line {i + 1}</div>
                  <dl>
                    {itemKeys
                      .filter((k) => k !== 'currency' || item.currency != null)
                      .map((k) => {
                        const value = item[k];
                        const proof = (item.evidence as Record<string, Proof> | undefined)?.[k];
                        return (
                          <div key={k}>
                            <dt>{label(k)}</dt>
                            <dd>
                              {typeof value === 'number' || typeof value === 'string' ? (
                                value
                              ) : (
                                <Missing />
                              )}
                              {proof && (
                                <button
                                  className="cite-btn"
                                  aria-label={`Show evidence for line ${i + 1} ${label(k)}`}
                                  onClick={() => cite({ label: `Line ${i + 1} · ${label(k)}`, proof })}
                                >
                                  <LocateFixed size={14} />
                                  {proof.cell || `p. ${proof.page}`}
                                </button>
                              )}
                            </dd>
                          </div>
                        );
                      })}
                  </dl>
                </li>
              ))}
            </ol>
          ) : (
            <Empty title="No line items extracted">
              No individual charges were returned for this invoice.
            </Empty>
          ))}
        {tab === 'Revision history' && (
          <section aria-label="Revision history">
            {!full && !error ? (
              <Loading>Loading revision history…</Loading>
            ) : full?.history?.length ? (
              <ol className="revisions">
                {full.history.map((r) => (
                  <li key={r.version}>
                    <div>
                      <b>Revision {r.version}</b> · {r.actor}
                    </div>
                    <time dateTime={r.at}>{datetime(r.at)}</time>
                    <p>{r.reason}</p>
                    <dl>
                      {Object.entries(r.after).map(([k, v]) => (
                        <div key={k}>
                          <dt>{label(k)}</dt>
                          <dd>
                            <del>{r.before[k as Field] ?? 'Not provided'}</del>
                            <span aria-label="changed to"> → </span>
                            {v ?? 'Not provided'}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  </li>
                ))}
              </ol>
            ) : (
              !error && (
                <Empty title="No corrections yet">
                  Saved edits appear here with their author, reason and previous values.
                </Empty>
              )
            )}
          </section>
        )}
        {tab === 'JSON' && (
          <div className="json-block">
            <div className="table-label">
              <Braces size={14} /> Invoice response
            </div>
            <pre>{JSON.stringify(current, null, 2)}</pre>
          </div>
        )}
      </section>
      {portal?.provider === 'AT&T' && portal.url === 'https://www.att.com/acctsvcs/fastpay/' && (
        <aside className="handoff">
          <div className="eyebrow">Optional · external service</div>
          <a href={portal.url} target="_blank" rel="noopener noreferrer">
            Open AT&amp;T payment portal <ExternalLink size={14} />
          </a>
          <p>Leaving LedgerLens does not submit or verify payment.</p>
        </aside>
      )}
      {editing && <Correction invoice={current} saved={commit} close={() => setEditing(false)} />}
    </div>
  );
}
