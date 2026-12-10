'use client';
import { AlertCircle, ChevronLeft, ChevronRight, Files, LoaderCircle, RotateCw, X } from 'lucide-react';
import { useEffect, useId, useRef, type ReactNode } from 'react';
import { messageOf } from '@/lib/api';
import { titleCase } from '@/lib/display';

export function Heading({
  kicker,
  title,
  children,
  action,
}: {
  kicker: string;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div>
        <div className="eyebrow">
          <i />
          {kicker}
        </div>
        <h1>{title}</h1>
        {children && <p>{children}</p>}
      </div>
      {action}
    </header>
  );
}
export function Badge({ value, children }: { value: string; children?: ReactNode }) {
  return (
    <span className={`badge ${value.replace(/[^a-z_]/g, '')}`}>
      <i />
      {children ?? titleCase(value)}
    </span>
  );
}
export function Missing() {
  return <span className="missing">Not provided</span>;
}
export function Empty({
  title,
  children,
  action,
}: {
  title: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <div className="empty-glyph">
        <Files aria-hidden="true" size={22} />
      </div>
      <h3>{title}</h3>
      <p>{children}</p>
      {action}
    </div>
  );
}
export function Loading({ children }: { children: ReactNode }) {
  return (
    <div className="loading" role="status">
      <LoaderCircle size={17} aria-hidden="true" className="spin" />
      {children}
    </div>
  );
}
export function Problem({
  error,
  retry,
  heading = 'Request unsuccessful',
}: {
  error: unknown;
  retry?: () => unknown;
  heading?: string;
}) {
  return (
    <div className="problem" role="alert">
      <AlertCircle size={18} aria-hidden="true" />
      <div>
        <strong>{heading}</strong>
        <p>{messageOf(error)}</p>
      </div>
      {retry && (
        <button className="btn small" onClick={retry}>
          <RotateCw size={14} />
          Retry
        </button>
      )}
    </div>
  );
}
export function Pager({
  offset,
  total,
  limit,
  change,
  noun = 'documents',
}: {
  offset: number;
  total: number;
  limit: number;
  change: (offset: number) => void;
  noun?: string;
}) {
  return (
    <div className="pager">
      <span>
        {total ? `${Math.min(offset + 1, total)}–${Math.min(offset + limit, total)} of ${total}` : '0'}{' '}
        {noun}
      </span>
      <div>
        <button
          className="iconbtn"
          type="button"
          disabled={!offset}
          onClick={() => change(Math.max(0, offset - limit))}
          aria-label={`Previous ${noun}`}
        >
          <ChevronLeft />
        </button>
        <button
          className="iconbtn"
          type="button"
          disabled={offset + limit >= total}
          onClick={() => change(offset + limit)}
          aria-label={`Next ${noun}`}
        >
          <ChevronRight />
        </button>
      </div>
    </div>
  );
}
export function Dialog({
  title,
  close,
  children,
  busy = false,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  busy?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const d = ref.current;
    const prior = document.activeElement;
    d?.showModal();
    return () => {
      d?.close();
      if (prior instanceof HTMLElement && prior.isConnected) prior.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) close();
      }}
    >
      <div className="dialog-head">
        <div className="eyebrow">
          <i />
          Workspace action
        </div>
        <button
          className="iconbtn"
          aria-label="Close dialog"
          type="button"
          onClick={close}
          disabled={busy}
        >
          <X />
        </button>
      </div>
      <h2 id={id}>{title}</h2>
      {children}
    </dialog>
  );
}
