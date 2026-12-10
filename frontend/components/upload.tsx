'use client';
import { useId, useRef, useState } from 'react';
import Link from 'next/link';
import { useSWRConfig } from 'swr';
import { ArrowUpFromLine, FileText, Upload, X, Check } from 'lucide-react';
import { API, request } from '@/lib/api';
import { bytes, detailHref } from '@/lib/display';
import type { UploadResult } from '@/lib/types';
import { Dialog, Problem } from './ui';

const accept = '.pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv';
function invalid(files: File[]) {
  if (files.length > 12) return 'Choose at most 12 files per batch.';
  for (const f of files) {
    if (!/\.(pdf|jpe?g|png|tiff?|xlsx?|csv)$/i.test(f.name)) return `${f.name} is not supported.`;
    if (!f.size) return `${f.name} is empty.`;
    if (f.size > 32 * 1024 * 1024) return `${f.name} exceeds 32 MiB.`;
  }
  if (files.reduce((n, f) => n + f.size, 0) >= 64 * 1024 * 1024)
    return 'Split this batch into requests smaller than 64 MiB.';
  return '';
}
export function UploadAction() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className="btn primary" onClick={() => setOpen(true)}>
        <Upload size={17} />
        Upload documents
      </button>
      {open && <UploadDialog close={() => setOpen(false)} />}
    </>
  );
}
function UploadDialog({ close }: { close: () => void }) {
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [result, setResult] = useState<UploadResult | null>(null);
  const [over, setOver] = useState(false);
  const { mutate } = useSWRConfig();
  const input = useRef<HTMLInputElement>(null);
  const id = useId();
  const problem = invalid(files);
  function add(list: File[]) {
    setFiles((prev) => [...prev, ...list]);
    setError(null);
  }
  async function submit() {
    if (!files.length || busy || problem) return;
    const body = new FormData();
    files.forEach((f) => body.append('files', f));
    setBusy(true);
    setError(null);
    try {
      const response = await request<UploadResult>(`${API}/documents`, { method: 'POST', body });
      setResult(response);
      void mutate((k) => typeof k === 'string' && k.startsWith(`${API}/documents?`));
    } catch (e) {
      setError(e as Error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog title="Upload documents" close={close} busy={busy}>
      {result ? (
        <>
          <p className="description" role="status">
            The API returned {result.documents.length} file receipt
            {result.documents.length === 1 ? '' : 's'}. Open a record to follow processing.
          </p>
          <ul className="filelist">
            {result.documents.map((d, i) => (
              <li key={`${d.id}-${i}`}>
                <Check size={17} />
                <div>
                  <Link href={detailHref(d.id)} onClick={close}>
                    {files[i]?.name || d.filename}
                  </Link>
                  <small>
                    {d.duplicate ? `Already on file · ${d.filename}` : 'Accepted'} · {d.status}
                  </small>
                </div>
              </li>
            ))}
          </ul>
          <div className="dialog-foot">
            <button className="btn primary" onClick={close}>
              Done
            </button>
          </div>
        </>
      ) : (
        <>
          <p className="description">
            Choose up to 12 financial documents. Originals are retained for evidence review.
          </p>
          <fieldset disabled={busy} className="plain">
            <div
              className={`dropbox ${over ? 'over' : ''}`}
              onDragOver={(e) => {
                e.preventDefault();
                setOver(true);
              }}
              onDragLeave={() => setOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setOver(false);
                if (!busy) add(Array.from(e.dataTransfer.files));
              }}
            >
              <ArrowUpFromLine size={27} />
              <strong>Drop documents here</strong>
              <label className="file-pick" htmlFor={id}>
                Choose files
                <input
                  ref={input}
                  id={id}
                  aria-label="Choose files"
                  type="file"
                  multiple
                  accept={accept}
                  onChange={(e) => {
                    add(Array.from(e.target.files ?? []));
                    e.target.value = '';
                  }}
                />
              </label>
              <small>
                PDF, JPG, PNG, TIFF, XLSX, XLS, CSV
                <br />
                32 MiB per file · 64 MiB request limit
              </small>
            </div>
            {files.length > 0 && (
              <ul className="filelist">
                {files.map((f, i) => (
                  <li key={i}>
                    <FileText size={16} />
                    <div>
                      {f.name}
                      <small>{bytes(f.size)}</small>
                    </div>
                    <button
                      type="button"
                      className="iconbtn"
                      aria-label={`Remove ${f.name}`}
                      onClick={() => {
                        setFiles((prev) => prev.filter((_, j) => j !== i));
                        setError(null);
                      }}
                    >
                      <X />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </fieldset>
          {problem && (
            <p className="inline-error" role="alert">
              {problem}
            </p>
          )}
          {error && <Problem error={error} />}
          <div className="dialog-foot">
            <button className="btn" disabled={busy} onClick={close}>
              Cancel
            </button>
            <button
              className="btn primary"
              onClick={submit}
              disabled={!files.length || !!problem || busy}
            >
              {busy ? 'Submitting…' : 'Submit files'}
            </button>
          </div>
        </>
      )}
    </Dialog>
  );
}
