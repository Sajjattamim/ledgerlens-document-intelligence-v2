'use client';
import { useState } from 'react';
import { ApiError, invoiceUrl, request, sendJSON } from '@/lib/api';
import { fieldLabels, type Field, type Fields, type Invoice } from '@/lib/types';
import { Dialog, Problem } from './ui';

const keys = Object.keys(fieldLabels) as Field[];
export function Correction({
  invoice,
  close,
  saved,
}: {
  invoice: Invoice;
  close: () => void;
  saved: (i: Invoice) => void;
}) {
  // Pin the draft to the revision the reviewer actually saw; polling must not rebase it.
  const [base, setBase] = useState(invoice),
    [draft, setDraft] = useState<Fields>({ ...invoice.fields });
  const [reason, setReason] = useState(''),
    [busy, setBusy] = useState(false),
    [error, setError] = useState<Error | null>(null),
    [conflict, setConflict] = useState(false);
  const changes: Partial<Fields> = {};
  for (const k of keys) {
    const value = draft[k]?.trim() || null;
    if (value !== (base.fields[k] ?? null)) changes[k] = value;
  }
  const valid = Object.keys(changes).length > 0 && reason.trim().length >= 3;
  async function save() {
    if (!valid || busy || conflict) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await sendJSON<Invoice>(invoiceUrl(base.id), 'PATCH', {
        version: base.version,
        changes,
        reason: reason.trim(),
      });
      saved(updated);
      close();
    } catch (e) {
      setError(e as Error);
      setConflict(e instanceof ApiError && e.status === 409);
    } finally {
      setBusy(false);
    }
  }
  async function reload() {
    setBusy(true);
    try {
      const latest = await request<Invoice>(invoiceUrl(base.id));
      setBase(latest);
      setDraft({ ...latest.fields });
      setReason('');
      setConflict(false);
      setError(null);
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title="Correct invoice" close={close} busy={busy}>
      <p className="description">
        Editing revision {base.version}. Leave a field blank to clear it. Original evidence is retained.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <fieldset disabled={busy} className="plain">
          <div className="edit-grid">
            {keys.map((k) => (
              <label key={k} className="field">
                {fieldLabels[k]}
                <input
                  autoComplete="off"
                  maxLength={256}
                  value={draft[k] ?? ''}
                  inputMode={['subtotal', 'tax', 'total'].includes(k) ? 'decimal' : 'text'}
                  onChange={(e) => setDraft({ ...draft, [k]: e.target.value })}
                />
              </label>
            ))}
          </div>
          <label className="field reason">
            Reason for correction
            <textarea
              value={reason}
              minLength={3}
              maxLength={400}
              required
              rows={2}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
        </fieldset>
        {error && (
          <Problem
            error={error}
            heading={conflict ? 'Revision conflict' : 'Could not save correction'}
          />
        )}{' '}
        {conflict && (
          <div className="conflict">
            <p>Your draft has not been saved. Reload to discard it and review the latest values.</p>
            <button className="btn" type="button" disabled={busy} onClick={reload}>
              Reload latest revision
            </button>
          </div>
        )}
        <div className="dialog-foot">
          <span className="mini">{Object.keys(changes).length} changed fields</span>
          <button type="button" className="btn" disabled={busy} onClick={close}>
            Cancel
          </button>
          <button className="btn primary" disabled={!valid || busy || conflict}>
            {busy ? 'Working…' : 'Save correction'}
          </button>
        </div>
      </form>
    </Dialog>
  );
}
