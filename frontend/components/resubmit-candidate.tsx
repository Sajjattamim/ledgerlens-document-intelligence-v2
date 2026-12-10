'use client';

import { label } from '@/lib/display';
import type { Invoice } from '@/lib/types';
import { Pager } from './ui';

type Candidate = Pick<
  Invoice,
  'fields' | 'evidence' | 'method' | 'issues' | 'line_items' | 'first_page' | 'last_page'
>;
interface Reading {
  candidate: Candidate;
  current_invoice_id: string | null;
  current_version: number | null;
  differences: { field: string; current: string | null; candidate: string | null }[];
}
export interface CandidateResult {
  run_id: string;
  offset: number;
  total: number;
  unmatched_current: number;
  records: Reading[];
}
export function CandidateReading({
  result,
  change,
}: {
  result: CandidateResult;
  change: (offset: number) => void;
}) {
  return (
    <section className="ops-candidate" aria-label="Candidate result">
      <h3>Candidate reading</h3>
      {result.total === 0 && <p>No invoice records were extracted. This is not a verified match.</p>}
      {result.unmatched_current > 0 && (
        <p>{result.unmatched_current} current record(s) were not matched to a candidate.</p>
      )}
      {result.records.map(({ candidate: inv, current_version, differences }, i) => (
        <div key={result.offset + i}>
          <p>
            <bdi>{inv.fields.invoice_number ?? 'Unnumbered invoice'}</bdi> ·{' '}
            <bdi>{inv.fields.supplier_name ?? 'Supplier not provided'}</bdi>
          </p>
          <p className="mini">
            Pages / blocks {inv.first_page}–{inv.last_page} · {inv.method}
          </p>
          {current_version === null ? (
            <p>No unambiguous current record to compare.</p>
          ) : (
            <>
              <p>Compared with revision {current_version}</p>
              {differences.length ? (
                <div className="ops-scroll">
                  <table className="ops-differences">
                    <caption>Invoice field differences at the time of this run</caption>
                    <thead>
                      <tr>
                        <th scope="col">Field</th>
                        <th scope="col">Reviewed value</th>
                        <th scope="col">Candidate</th>
                      </tr>
                    </thead>
                    <tbody>
                      {differences.map((d) => (
                        <tr key={d.field}>
                          <th scope="row">{label(d.field)}</th>
                          <td>
                            <bdi>{d.current ?? 'Not provided'}</bdi>
                          </td>
                          <td>
                            <bdi>{d.candidate ?? 'Not provided'}</bdi>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p>No invoice field differences in this comparison.</p>
              )}
            </>
          )}
          <details>
            <summary>Candidate fields and evidence</summary>
            <dl className="ops-fields">
              {Object.entries(inv.fields).map(([key, value]) => {
                const proof = inv.evidence[key as keyof typeof inv.evidence];
                return (
                  <div key={key}>
                    <dt>{label(key)}</dt>
                    <dd>
                      <bdi>{value ?? 'Not provided'}</bdi>
                      {proof && (
                        <small>
                          Page / block {proof.page}
                          {proof.cell && ` · ${proof.cell}`} · <q dir="auto">{proof.quote}</q>
                        </small>
                      )}
                    </dd>
                  </div>
                );
              })}
            </dl>
          </details>
          <p className="mini">
            {inv.line_items.length} extracted line item(s) · {inv.issues.length} candidate finding(s)
          </p>
          {inv.issues.length > 0 && (
            <details>
              <summary>Candidate validation findings</summary>
              <ul>
                {inv.issues.map((v, n) => (
                  <li key={n}>
                    {label(v.field)}: {v.message}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      ))}
      {result.total > 1 && (
        <Pager
          offset={result.offset}
          total={result.total}
          limit={1}
          change={change}
          noun="candidate records"
        />
      )}
    </section>
  );
}
