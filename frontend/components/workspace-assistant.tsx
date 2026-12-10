'use client';

import { useEffect, useId, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { MessageSquare, Send, ShieldCheck, X } from 'lucide-react';
import { useSWRConfig } from 'swr';
import { API, ApiError, documentUrl, invoiceUrl, messageOf, request, sendJSON } from '@/lib/api';
import { detailHref } from '@/lib/display';
import { useInteractive } from '@/lib/interactive';
import { fieldLabels, type Field, type Status } from '@/lib/types';
import '@/app/assistant.css';

const root = `${API}/assistant`;
const languages = {
  auto: 'Auto (message language)',
  en: 'English',
  bn: 'বাংলা',
  es: 'Español',
  fr: 'Français',
};
type Language = Exclude<keyof typeof languages, 'auto'>;
type Shortcut = 'queue' | 'review' | 'document';
type Source = { document_id: string; filename: string };
type DocumentContext = {
  id: string;
  filename: string;
  status: Status;
  attempts: number;
  invoice_count: number;
  records: { id: string; number: string | null; version: number; page: number }[];
};
type Answer = {
  reply: string;
  language: Language;
  mode: 'local' | 'azure';
  model_status: string;
  inference_verified: boolean;
  actual_model: string | null;
  sources: Source[];
  document: DocumentContext | null;
};
type Config = { azure_active: boolean; azure_configured: boolean; configured_model: string | null };
type Action = 'correct_field' | 'retry_document';
type Proposal = {
  proposal_id: string;
  action: Action;
  document_id: string;
  filename: string;
  invoice_id: string | null;
  invoice_number: string | null;
  page: number | null;
  field: Field | 'status';
  before: string | null;
  after: string | null;
  expected_version: number;
  reason: string;
  expires_at: number;
  language: Language;
  summary: string;
};
type Receipt = {
  document_id: string;
  invoice_id: string | null;
  version: number | null;
  language: Language;
  reply: string;
};
type Turn = { question: string; answer?: Answer; receipt?: Receipt };
const titles = { queue: 'Queue summary', review: 'Review flags', document: 'This document' };
const documentPath = /^\/documents\/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/;

function DraftForm({
  doc,
  action,
  busy,
  back,
  prepare,
}: {
  doc: DocumentContext;
  action: Action;
  busy: boolean;
  back: () => void;
  prepare: (body: Record<string, unknown>) => void;
}) {
  const [invoice, setInvoice] = useState('');
  const [field, setField] = useState<Field | ''>('');
  const [value, setValue] = useState('');
  const [clear, setClear] = useState(false);
  const [reason, setReason] = useState('');
  const record = doc.records.find((i) => i.id === invoice);
  const correct = action === 'correct_field';
  const valid = reason.trim().length >= 3 && (!correct || (record && field && (clear || value.trim())));
  return (
    <form
      className="wa-card"
      aria-label="Prepare a change"
      onSubmit={(e) => {
        e.preventDefault();
        if (!valid || busy) return;
        prepare({
          action,
          document_id: doc.id,
          reason: reason.trim(),
          ...(correct && record
            ? {
                invoice_id: record.id,
                version: record.version,
                field,
                value: clear ? null : value.trim(),
              }
            : { attempts: doc.attempts }),
        });
      }}
    >
      <h3>{correct ? 'Draft a field correction' : 'Draft a processing retry'}</h3>
      <p>
        <bdi>{doc.filename}</bdi>
      </p>
      <p className="mini">Preparing a proposal does not change the record.</p>
      <fieldset disabled={busy} className="wa-fields">
        {correct && (
          <>
            <label className="field">
              Invoice record
              <select required value={invoice} onChange={(e) => setInvoice(e.target.value)}>
                <option value="">Choose a record</option>
                {doc.records.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.number || 'Unnumbered'} · p. {r.page} · revision {r.version} · {r.id}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              Field to correct
              <select
                required
                value={field}
                onChange={(e) => {
                  setField(e.target.value as Field);
                  setValue('');
                  setClear(false);
                }}
              >
                <option value="">Choose a field</option>
                {Object.entries(fieldLabels).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              Proposed value
              <input
                maxLength={256}
                autoComplete="off"
                value={value}
                disabled={clear}
                required={!clear}
                onChange={(e) => setValue(e.target.value)}
              />
            </label>
            <label className="wa-check">
              <input type="checkbox" checked={clear} onChange={(e) => setClear(e.target.checked)} />
              Clear this field instead
            </label>
          </>
        )}
        <label className="field">
          Reason for change
          <input
            required
            minLength={3}
            maxLength={240}
            autoComplete="off"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
      </fieldset>
      <div className="wa-buttons">
        <button type="button" className="btn" disabled={busy} onClick={back}>
          Back
        </button>
        <button className="btn primary" disabled={!valid || busy}>
          Prepare proposal
        </button>
      </div>
    </form>
  );
}

function ReviewCard({
  p,
  busy,
  confirm,
  cancel,
}: {
  p: Proposal;
  busy: boolean;
  confirm: () => void;
  cancel: () => void;
}) {
  const [checked, setChecked] = useState(false);
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(
      () => setExpired(true),
      Math.max(0, p.expires_at * 1000 - Date.now()),
    );
    return () => window.clearTimeout(timer);
  }, [p.expires_at]);
  const correcting = p.action === 'correct_field';
  return (
    <section className="wa-card wa-review" aria-label="Proposal details">
      <div className="wa-kicker">Not applied</div>
      <h3>Review proposed change</h3>
      <p lang={p.language}>{p.summary}</p>
      <dl>
        <dt>Document</dt>
        <dd>
          <bdi>{p.filename}</bdi>
          <small className="mono">{p.document_id}</small>
        </dd>
        {correcting && (
          <>
            <dt>Invoice</dt>
            <dd>
              <bdi>{p.invoice_number || 'Unnumbered'}</bdi> · p. {p.page}
              <small className="mono">{p.invoice_id}</small>
            </dd>
          </>
        )}
        <dt>{correcting ? 'Revision' : 'Failed attempt'}</dt>
        <dd>{p.expected_version}</dd>
        <dt>Field</dt>
        <dd>{p.field === 'status' ? 'Processing status' : fieldLabels[p.field]}</dd>
        <dt>Before</dt>
        <dd>
          <bdi>{p.before ?? '(empty)'}</bdi>
        </dd>
        <dt>After</dt>
        <dd>
          <bdi>{p.after ?? '(clear field)'}</bdi>
        </dd>
        <dt>Reason</dt>
        <dd>
          <bdi>{p.reason}</bdi>
        </dd>
        <dt>Expires</dt>
        <dd>{new Date(p.expires_at * 1000).toLocaleTimeString()}</dd>
      </dl>
      {expired ? (
        <p role="status">This proposal has expired. Prepare a new one.</p>
      ) : (
        <label className="wa-check">
          <input
            type="checkbox"
            checked={checked}
            disabled={busy}
            onChange={(e) => setChecked(e.target.checked)}
          />
          I reviewed the target, values and reason
        </label>
      )}
      <div className="wa-buttons">
        <button type="button" className="btn" disabled={busy} onClick={cancel}>
          Discard proposal
        </button>
        <button
          type="button"
          className="btn primary"
          disabled={!checked || busy || expired}
          onClick={() => {
            if (checked && !expired) confirm();
          }}
        >
          Confirm change
        </button>
      </div>
    </section>
  );
}

function Transcript({ turns, close }: { turns: Turn[]; close: () => void }) {
  return (
    <div
      role="log"
      aria-label="Conversation"
      aria-live="polite"
      aria-relevant="additions"
      className="wa-turns"
    >
      {turns.map(({ question, answer, receipt }, i) => (
        <article key={i} className="wa-turn">
          <p className="wa-question">
            <span className="wa-kicker">You</span>
            <bdi>{question}</bdi>
          </p>
          {answer && (
            <div className="wa-reply">
              <span className="wa-kicker">
                {answer.mode === 'azure' && answer.inference_verified
                  ? `Interpreted by ${answer.actual_model} · local data`
                  : 'Local workflow'}
              </span>
              <p lang={answer.language}>{answer.reply}</p>
              {answer.mode === 'local' && answer.model_status !== 'not_requested' && (
                <small>Azure did not complete this request. This answer uses local rules.</small>
              )}
              {answer.sources.length > 0 && (
                <ul aria-label="Workspace sources">
                  {answer.sources.map((s) => (
                    <li key={s.document_id}>
                      <Link prefetch={false} href={detailHref(s.document_id)} onClick={close}>
                        <bdi>{s.filename}</bdi>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {receipt && (
            <div className="wa-reply">
              <span className="wa-kicker">Confirmed by workspace</span>
              <p lang={receipt.language}>{receipt.reply}</p>
            </div>
          )}
        </article>
      ))}
    </div>
  );
}

function AssistantPanel({ documentId, close }: { documentId?: string; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const lock = useRef(false);
  const [busy, setBusy] = useState<'read' | 'prepare' | 'confirm' | 'cancel' | null>(null);
  const [config, setConfig] = useState<Config | null>(null);
  const [configError, setConfigError] = useState(false);
  const [language, setLanguage] = useState<keyof typeof languages>('auto');
  const [input, setInput] = useState('');
  const [consent, setConsent] = useState(false);
  const [includeDoc, setIncludeDoc] = useState(false);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [target, setTarget] = useState<DocumentContext | null>(null);
  const [draft, setDraft] = useState<Action | null>(null);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [error, setError] = useState('');
  const { mutate } = useSWRConfig();
  useEffect(() => {
    const node = dialog.current!;
    const opener = document.activeElement;
    node.showModal();
    let live = true;
    request<Config>(`${root}/status`).then(
      (result) => {
        if (live) setConfig(result);
      },
      () => {
        if (live) setConfigError(true);
      },
    );
    return () => {
      live = false;
      node.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'nearest' });
  }, [turns, draft, proposal, error]);

  function start(kind: NonNullable<typeof busy>) {
    if (lock.current) return false;
    lock.current = true;
    setBusy(kind);
    setError('');
    return true;
  }
  function finish() {
    lock.current = false;
    setBusy(null);
  }
  function append(turn: Turn) {
    setTurns((prev) => [...prev.slice(-19), turn]);
  }
  async function ask(shortcut?: Shortcut) {
    const typed = input.trim();
    if ((!shortcut && !typed) || draft || proposal || !start('read')) return;
    const useCloud = !shortcut && consent && config?.azure_active === true;
    setConsent(false); // Consent never carries into another turn or a shortcut.
    const context =
      documentId && (shortcut === 'document' || (!shortcut && includeDoc))
        ? { document_id: documentId }
        : {};
    try {
      const answer = await sendJSON<Answer>(`${root}/chat`, 'POST', {
        language,
        ...context,
        ...(shortcut ? { topic: shortcut } : { message: typed, use_azure: useCloud }),
      });
      append({ question: shortcut ? titles[shortcut] : typed, answer });
      setTarget(answer.document?.id === documentId ? answer.document : null);
      if (!shortcut) setInput('');
    } catch (e) {
      setError(messageOf(e));
    } finally {
      finish();
    }
  }
  async function prepare(body: Record<string, unknown>) {
    if (!draft || !target || !start('prepare')) return;
    try {
      const lang = language === 'auto' ? turns.at(-1)?.answer?.language || 'en' : language;
      const p = await sendJSON<Proposal>(`${root}/proposals`, 'POST', { ...body, language: lang });
      setDraft(null);
      setProposal(p);
    } catch (e) {
      setError(messageOf(e));
      if (e instanceof ApiError && e.status === 409) {
        setTarget(null);
        setDraft(null);
      }
    } finally {
      finish();
    }
  }
  async function decide(confirmed: boolean) {
    if (!proposal || !start(confirmed ? 'confirm' : 'cancel')) return;
    try {
      if (confirmed) {
        const receipt = await sendJSON<Receipt>(`${root}/proposals/confirm`, 'POST', {
          proposal_id: proposal.proposal_id,
          confirmed: true,
        });
        append({ question: 'Confirm reviewed change', receipt });
        void mutate(
          (k) =>
            typeof k === 'string' &&
            (k === documentUrl(receipt.document_id) ||
              (receipt.invoice_id && k === invoiceUrl(receipt.invoice_id)) ||
              k.startsWith(`${API}/documents?`) ||
              k.startsWith(`${API}/operations/`)),
        );
      } else {
        await sendJSON<void>(`${root}/proposals/cancel`, 'POST', { proposal_id: proposal.proposal_id });
      }
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 409
          ? messageOf(e)
          : `No receipt received. Check the record before preparing another proposal. ${messageOf(e)}`,
      );
    } finally {
      setProposal(null);
      setTarget(null);
      finish(); // Never replay a write after a timeout or rebase a stale draft.
    }
  }
  const composing = !draft && !proposal;
  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      className="wa-dialog"
      onCancel={(e) => {
        e.preventDefault();
        if (busy !== 'confirm') close();
      }}
    >
      <header className="wa-header">
        <div>
          <div className="wa-kicker">
            <ShieldCheck size={14} aria-hidden="true" /> Operator workspace
          </div>
          <h2 id={titleId}>Workspace assistant</h2>
        </div>
        <button
          type="button"
          className="iconbtn"
          onClick={close}
          disabled={busy === 'confirm'}
          aria-label="Close workspace assistant"
        >
          <X size={19} />
        </button>
      </header>
      <div className="wa-scroll">
        <p className="wa-intro">
          Ask about the queue or a document. Changes are shown for review before you can apply them.
        </p>
        <div className="wa-tools">
          <label className="field">
            Reply language
            <select
              value={language}
              disabled={!!busy || !composing}
              onChange={(e) => setLanguage(e.target.value as keyof typeof languages)}
            >
              {Object.entries(languages).map(([k, name]) => (
                <option key={k} value={k}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <div className="wa-shortcuts" aria-label="Local shortcuts">
            {(['queue', 'review', ...(documentId ? ['document'] : [])] as Shortcut[]).map((key) => (
              <button
                type="button"
                className="btn small"
                key={key}
                disabled={!!busy || !composing}
                onClick={() => void ask(key)}
              >
                {titles[key]}
              </button>
            ))}
          </div>
        </div>
        <Transcript turns={turns} close={close} />
        {target && composing && (
          <div className="wa-context">
            <div className="wa-kicker">Selected document</div>
            <bdi>{target.filename}</bdi>
            {target.records.length < target.invoice_count && (
              <p className="mini">
                Showing the first {target.records.length} records. Use Document review for the rest.
              </p>
            )}
            <div className="wa-buttons">
              {target.status === 'failed' && (
                <button
                  type="button"
                  className="btn"
                  disabled={!!busy}
                  onClick={() => setDraft('retry_document')}
                >
                  Draft retry
                </button>
              )}
              {target.status === 'completed' && target.records.length > 0 && (
                <button
                  type="button"
                  className="btn"
                  disabled={!!busy}
                  onClick={() => setDraft('correct_field')}
                >
                  Draft correction
                </button>
              )}
            </div>
          </div>
        )}
        {draft && target && (
          <DraftForm
            doc={target}
            action={draft}
            busy={!!busy}
            back={() => {
              setDraft(null);
              setError('');
            }}
            prepare={prepare}
          />
        )}
        {proposal && (
          <ReviewCard
            key={proposal.proposal_id}
            p={proposal}
            busy={!!busy}
            confirm={() => void decide(true)}
            cancel={() => void decide(false)}
          />
        )}
        {busy && (
          <p role="status" className="mini">
            {busy === 'read'
              ? 'Reading workspace…'
              : busy === 'prepare'
                ? 'Preparing review…'
                : busy === 'confirm'
                  ? 'Waiting for confirmation…'
                  : 'Discarding…'}
          </p>
        )}
        {error && (
          <p role="alert" className="wa-error">
            {error}
          </p>
        )}
        <div ref={end} />
      </div>
      {composing && (
        <form
          className="wa-compose"
          onSubmit={(e) => {
            e.preventDefault();
            void ask();
          }}
        >
          <label className="field">
            Message
            <textarea
              rows={2}
              maxLength={1200}
              autoComplete="off"
              placeholder="Ask a question, or type find: filename"
              value={input}
              disabled={!!busy}
              onChange={(e) => {
                setInput(e.target.value);
                setConsent(false);
              }}
            />
          </label>
          {documentId && (
            <label className="wa-check">
              <input
                type="checkbox"
                checked={includeDoc}
                disabled={!!busy}
                onChange={(e) => setIncludeDoc(e.target.checked)}
              />
              Use this document as local context
            </label>
          )}
          {config?.azure_active ? (
            <label className="wa-check">
              <input
                type="checkbox"
                checked={consent}
                disabled={!!busy || !input.trim()}
                onChange={(e) => setConsent(e.target.checked)}
              />
              Send only this typed message to Azure GPT-4.1 for interpretation. Do not include secrets or
              bill details.
            </label>
          ) : (
            <small className="mini">
              {configError
                ? 'Model status unavailable. Local chat is available.'
                : config
                  ? 'Local chat. Azure is not active.'
                  : 'Checking local model configuration…'}
            </small>
          )}
          <div className="wa-send">
            <span className="mini">
              {consent ? 'Azure · this message only' : 'Stays in this workspace'}
            </span>
            <button className="btn primary" disabled={!input.trim() || !!busy}>
              <Send size={15} aria-hidden="true" /> Send message
            </button>
          </div>
        </form>
      )}
    </dialog>
  );
}

function Launcher({ documentId }: { documentId?: string }) {
  const ready = useInteractive();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        className="wa-launcher"
        aria-label="Open workspace assistant"
        aria-haspopup="dialog"
        aria-expanded={open}
        disabled={!ready}
        onClick={() => setOpen(true)}
      >
        <MessageSquare size={19} aria-hidden="true" />
        <span>Assistant</span>
      </button>
      {open && <AssistantPanel documentId={documentId} close={() => setOpen(false)} />}
    </>
  );
}

export function WorkspaceAssistant() {
  const path = usePathname();
  const id = documentPath.exec(path)?.[1];
  if (!id && !/^\/(dashboard|review|search|reconciliation|evaluation|integrations)$/.test(path))
    return null;
  // Navigation and close unmount all conversation, preview and consent state. No browser storage.
  return <Launcher key={path} documentId={id} />;
}
