'use client';

import { useState, type FormEvent } from 'react';
import useSWR, { SWRConfig, useSWRConfig } from 'swr';
import { ClipboardCopy, Download, KeyRound, RefreshCw, Workflow } from 'lucide-react';
import { API, ApiError, request, sendJSON } from '@/lib/api';
import { datetime, detailHref } from '@/lib/display';
import { useInteractive } from '@/lib/interactive';
import { Badge, Dialog, Empty, Heading, Loading, Problem } from './ui';

type Recipe = {
  id: string;
  name: string;
  title: string;
  flow: 'events' | 'attachment';
  steps: string[];
};
const recipes: Recipe[] = [
  {
    id: 'crm',
    name: 'CRM',
    title: 'Prepare an invoice upsert',
    flow: 'events',
    steps: [
      'Poll on a schedule. For a completed or corrected event, use its document_id to read the current invoices. Other stages need no CRM action.',
      'Map each invoice.id to a unique external ID, version to the source revision, and fields.invoice_number, supplier_name, currency and total to your staging fields.',
      'Hold empty results or invoices with issues for review. Preview the upsert locally; a reviewed destination mapping and a separate CRM credential are required before enabling writes.',
    ],
  },
  {
    id: 'email',
    name: 'Email',
    title: 'Process an invoice attachment',
    flow: 'attachment',
    steps: [
      'Start with a saved test attachment. In a separately authorized mailbox flow, filter the intended folder and pass attachment bytes and filename, not a message body, URL or base64 string.',
      'Submit one file part named files per attachment. Keep each returned document ID alongside the source message and attachment IDs; a duplicate receipt points to the existing document.',
      'Poll status and read every invoice after completion. Stage a review note with invoice ID, number, currency and total. Do not mark mail read, send a reply or forward the attachment.',
    ],
  },
  {
    id: 'make',
    name: 'Make',
    title: 'Stage attachments in a scenario',
    flow: 'attachment',
    steps: [
      'Keep scheduling off. Use one test file bundle and HTTP → Make a request: POST, multipart/form-data, File part named files, mapped filename and binary data.',
      'Use an Iterator for documents[]; retain the ID and use HTTP GET for status. Use a bounded scheduled follow-up for queued or processing items, not a tight repeater.',
      'Route failures to review. For completed documents, iterate invoices[] and inspect the mapped bundle. Leave CRM, email and other destination modules disconnected.',
    ],
  },
  {
    id: 'zapier',
    name: 'Zapier',
    title: 'Stage a revision in a Zap',
    flow: 'events',
    steps: [
      'Keep the Zap off. Set up Schedule by Zapier and a Webhooks by Zapier GET (or a private authenticated HTTP action); read after from a persistent cursor, initially 0.',
      'Loop through events[] in ID order. Filter completed and corrected stages for the results GET. Handle skipped stages in the checkpoint logic too; a Filter that ends the Zap must not strand the cursor.',
      'Map each invoice into a draft record. Serialize checkpoint updates after the entire page succeeds; an independent loop iteration must not advance past another failed iteration. Do not publish the Zap.',
    ],
  },
  {
    id: 'n8n',
    name: 'n8n',
    title: 'Review binary file intake',
    flow: 'attachment',
    steps: [
      'Keep the workflow inactive. From a manual test input, pass a binary property to HTTP Request: POST, Form-Data, parameter type n8n Binary File, name files, input data field set to your binary property.',
      'Split Out documents; retain each id. Use HTTP Request for status, Switch on status, and a Wait node plus an attempt limit for queued or processing documents.',
      'On completed, GET results, Split Out invoices and use Edit Fields for a local preview. Route failed, empty or flagged data to review; do not attach a destination node.',
    ],
  },
  {
    id: 'power-automate',
    name: 'Power Automate',
    title: 'Build a cursor-based cloud flow',
    flow: 'events',
    steps: [
      'Keep the flow turned off. Configure Recurrence with concurrency 1, load a durable cursor, then use HTTP GET and Parse JSON for events, next_cursor and has_more.',
      'Use Apply to each in order. A Condition selects completed or corrected; read results by document_id and use Compose for each invoice.id, version and current fields.',
      'Persist next_cursor only on page success. Bound Do until pagination, resume next run, and use secure inputs/outputs for authenticated actions. Leave all send and create-record actions out.',
    ],
  },
];
const flows = {
  events: {
    scopes: ['events:read', 'invoices:read'],
    requests: `### Poll from the last committed delivery cursor (0 starts at the beginning)
GET {{base}}/integrations/events?after={{after}}&limit=100
Authorization: Bearer {{ledgerlens_key}}
Accept: application/json

# For completed or corrected events, bind document_id from events[].document_id.
# Process every event in order, then persist next_cursor. Drain while has_more;
# on failure keep the old cursor. Replays must not create a second destination record.`,
  },
  attachment: {
    scopes: ['documents:upload', 'documents:read', 'invoices:read'],
    requests: `### Submit the original PDF (202); place an authorized file at ./invoice.pdf first
POST {{base}}/documents
Authorization: Bearer {{ledgerlens_key}}
Content-Type: multipart/form-data; boundary=ledgerlens-example

--ledgerlens-example
Content-Disposition: form-data; name="files"; filename="invoice.pdf"
Content-Type: application/pdf

< ./invoice.pdf
--ledgerlens-example--

### For each documents[].id in the receipt, including duplicate:true
GET {{base}}/documents/{{document_id}}/status
Authorization: Bearer {{ledgerlens_key}}
Accept: application/json

# queued/processing: wait with backoff and a deadline; failed: stop for review.
# Only fetch results after completed. On timeout keep the ID for a later check.`,
  },
};
function recipeText(recipe: Recipe) {
  const flow = flows[recipe.flow];
  return `# ${recipe.name}: ${recipe.title}
# Manual HTTP recipe, not a native connector or an importable workflow.
# Required LedgerLens scopes: ${flow.scopes.join(', ')}
${recipe.steps.map((step, i) => `# ${i + 1}. ${step}`).join('\n')}
# Bind ledgerlens_key from a secret store. Never put its value in this file.
# Replace base with your fixed HTTPS workspace API. Do not follow redirects.
@base = https://ledgerlens.example.invalid${API}
${recipe.flow === 'events' ? '@after = 0\n' : ''}
### Check the credential (Bearer only; no browser cookie or CSRF header)
GET {{base}}/integrations/whoami
Authorization: Bearer {{ledgerlens_key}}
Accept: application/json

${flow.requests}

### Current records; bind document_id from the preceding response
GET {{base}}/documents/{{document_id}}/results
Authorization: Bearer {{ledgerlens_key}}
Accept: application/json

# Iterate invoices[]. Use id as the external ID and version as the revision guard.
# Preserve nulls and decimal strings. Hold missing results or issues for review.
# 401: replace invalid/expired/revoked key; 403: check scopes; 429: honor Retry-After.
# Stop here: no third-party request, payment, email or CRM write.
`;
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [notice, setNotice] = useState('');
  const ready = useInteractive();
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setNotice('Copied.');
    } catch {
      setNotice('Clipboard unavailable. Select and copy the text manually.');
    }
  }
  return (
    <span className="ic-copy">
      <button type="button" className="btn small" disabled={!ready || !text} onClick={copy}>
        <ClipboardCopy size={15} aria-hidden="true" />
        {label}
      </button>
      <span role="status" className="mini">
        {notice}
      </span>
    </span>
  );
}

function RecipeLibrary() {
  const [recipe, setRecipe] = useState(recipes[0]);
  const ready = useInteractive();
  const text = recipeText(recipe);
  return (
    <section className="panel" aria-labelledby="ic-recipes">
      <div className="panel-head">
        <div>
          <div className="eyebrow">Operator playbook</div>
          <h2 id="ic-recipes">Workflow recipes</h2>
          <p>Plain HTTP templates. Selecting or downloading one does not run it.</p>
        </div>
        <Workflow aria-hidden="true" size={22} />
      </div>
      <div className="panel-body ic-recipe-layout">
        <div className="stack">
          <label className="field">
            Choose a recipe
            <select
              disabled={!ready}
              value={recipe.id}
              onChange={(e) => setRecipe(recipes.find((item) => item.id === e.target.value)!)}
            >
              {recipes.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
          <div>
            <div className="eyebrow">Minimum scopes</div>
            <ul className="ic-scopes" aria-label="Recipe scopes">
              {flows[recipe.flow].scopes.map((s) => (
                <li key={s}>
                  <code>{s}</code>
                </li>
              ))}
            </ul>
          </div>
        </div>
        <div className="stack" key={recipe.id}>
          <div>
            <h3>{recipe.name}</h3>
            <p>{recipe.title}</p>
          </div>
          <ol className="ic-steps">
            {recipe.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          <details className="ic-details" open>
            <summary>HTTP requests and handling notes</summary>
            <pre className="ic-code" tabIndex={0} aria-label="HTTP recipe">
              {text}
            </pre>
          </details>
          <div className="row-actions">
            <a
              className="btn small"
              download={`${recipe.id}.http`}
              href={`data:text/plain;charset=utf-8,${encodeURIComponent(text)}`}
            >
              <Download aria-hidden="true" size={15} />
              Download .http
            </a>
            <CopyButton text={text} label="Copy recipe" />
          </div>
        </div>
      </div>
    </section>
  );
}

const endpoint = `${API}/integrations`;
const keysPath = `${endpoint}/keys`;
const firstPage = `${keysPath}?inactive_limit=10`;
const auditPath = `${endpoint}/audit?limit=12`;
type Scope = { id: string; label: string; description: string };
type KeyInfo = {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  created_by: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
};
type KeyList = { keys: KeyInfo[]; scope_catalog: Scope[]; base_path: string } & (
  { can_manage: false } | { can_manage: true; active_count: number; next_inactive_cursor: string | null }
);
type AdminList = Extract<KeyList, { can_manage: true }>;
type Issued = { key: KeyInfo; secret: string };

function ConnectionInfo({ path }: { path?: string }) {
  const ready = useInteractive();
  const base = ready && path === API ? `${window.location.origin}${path}` : '';
  return (
    <section className="panel" aria-labelledby="ic-address">
      <div className="panel-body stack">
        <div>
          <div className="eyebrow">Connection details</div>
          <h2 id="ic-address">LedgerLens API</h2>
        </div>
        <div className="ic-address">
          <label className="field">
            Workspace API base URL
            <input className="mono" readOnly value={base} placeholder="Awaiting API details" />
          </label>
          <CopyButton label="Copy base URL" text={base} />
        </div>
        <p className="mini">
          Use a scoped Bearer key with your HTTPS workspace, not a browser password or an Azure key.
          Check it with <code>GET {endpoint}/whoami</code>. LedgerLens does not sign in to a provider on
          your behalf.
        </p>
      </div>
    </section>
  );
}

function IssuedKey({ issued, close }: { issued: Issued; close: () => void }) {
  const [visible, setVisible] = useState(false);
  const [checking, setChecking] = useState(false);
  const [notice, setNotice] = useState('');
  async function check() {
    if (checking) return;
    setChecking(true);
    setNotice('Checking the key…');
    try {
      // The session-aware request helper deliberately cannot be used here: the
      // identity endpoint rejects mixed cookie + Bearer credentials. No custom URL.
      const res = await fetch(`${endpoint}/whoami`, {
        headers: { Authorization: `Bearer ${issued.secret}`, Accept: 'application/json' },
        mode: 'same-origin',
        credentials: 'omit',
        redirect: 'error',
        cache: 'no-store',
        referrerPolicy: 'no-referrer',
        signal: AbortSignal.timeout(10000),
      });
      if (res.ok && (await res.json()).id === issued.key.id)
        setNotice('Connection verified with LedgerLens. No external service was contacted.');
      else if (res.status === 401) setNotice('Key rejected. It may be revoked or expired.');
      else if (res.status === 429) setNotice('Request limit reached. Wait before checking again.');
      else setNotice('Connection not verified. Check the workspace and key permissions.');
    } catch {
      setNotice('Connection not verified. Check your connection and try again.');
    } finally {
      setChecking(false);
    }
  }
  return (
    <Dialog title="Save your integration key" close={close}>
      <p className="description">
        The secret for <strong>{issued.key.name}</strong> is available only here. Save it in your
        workflow’s credential store before closing. If lost, issue a replacement and revoke this key.
      </p>
      <div className="stack">
        <div>
          <span className="mini">Public prefix</span>
          <p>
            <code>{issued.key.prefix}</code>
          </p>
        </div>
        {visible && (
          <label className="field">
            One-time secret
            <input
              className="mono"
              readOnly
              autoComplete="off"
              spellCheck={false}
              value={issued.secret}
            />
          </label>
        )}
        <div className="row-actions">
          <CopyButton label="Copy key" text={issued.secret} />
          <button
            type="button"
            className="btn small"
            aria-pressed={visible}
            onClick={() => setVisible(!visible)}
          >
            {visible ? 'Hide key' : 'Show key'}
          </button>
        </div>
        <div>
          <button type="button" className="btn" disabled={checking} onClick={check}>
            Test connection
          </button>
          <p className="mini" role="status">
            {notice}
          </p>
        </div>
      </div>
      <div className="dialog-foot">
        <button type="button" className="btn primary" onClick={close}>
          Done
        </button>
      </div>
    </Dialog>
  );
}

function IssueKey({
  scopes,
  previous,
  close,
}: {
  scopes: Scope[];
  previous?: KeyInfo;
  close: () => void;
}) {
  const [name, setName] = useState(previous ? `${previous.name.slice(0, 68)} replacement` : '');
  const [selected, setSelected] = useState<string[]>(() =>
    scopes.filter((s) => previous?.scopes.includes(s.id)).map((s) => s.id),
  );
  const [days, setDays] = useState(
    previous
      ? String(
          Math.round((Date.parse(previous.expires_at) - Date.parse(previous.created_at)) / 86400000),
        )
      : '30',
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  // Only this mounted dialog owns the creation response. Never put it in SWR,
  // storage, a URL or a server component. Closing destroys the one-time secret.
  const [issued, setIssued] = useState<Issued | null>(null);
  const ttl = Number(days);
  const valid =
    name.trim().length > 0 && selected.length > 0 && Number.isInteger(ttl) && ttl >= 1 && ttl <= 90;
  async function issue(e: FormEvent) {
    e.preventDefault();
    if (!valid || busy) return;
    setBusy(true);
    setError(null);
    try {
      setIssued(
        await sendJSON<Issued>(keysPath, 'POST', {
          name: name.trim(),
          scopes: selected,
          expires_in_days: ttl,
        }),
      );
    } catch (err) {
      setError(err as Error);
    } finally {
      setBusy(false);
    }
  }
  if (issued) return <IssuedKey issued={issued} close={close} />;
  return (
    <Dialog
      title={previous ? 'Issue replacement key' : 'Create integration key'}
      busy={busy}
      close={close}
    >
      <p className="description">
        {previous
          ? `The old key (${previous.prefix}) stays valid. Switch the workflow to its replacement, test it, then revoke the old key.`
          : 'Name the workflow and grant only the scopes its requests need.'}
      </p>
      <form onSubmit={issue}>
        <fieldset disabled={busy} className="plain stack">
          <label className="field">
            Key name
            <input
              required
              autoComplete="off"
              maxLength={80}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label className="field">
            Expires in days
            <input
              required
              type="number"
              min={1}
              max={90}
              step={1}
              value={days}
              onChange={(e) => setDays(e.target.value)}
              aria-describedby="ic-ttl"
            />
          </label>
          <p className="mini" id="ic-ttl">
            Choose 1–90 days. Keys cannot be issued without an expiry.
          </p>
          <fieldset className="ic-scope-picker">
            <legend>Allowed scopes</legend>
            {scopes.map((s) => (
              <label key={s.id}>
                <input
                  type="checkbox"
                  checked={selected.includes(s.id)}
                  onChange={(e) =>
                    setSelected(
                      e.target.checked ? [...selected, s.id] : selected.filter((id) => id !== s.id),
                    )
                  }
                />
                <span>
                  <strong>{s.label}</strong> <code>{s.id}</code>
                  <small>{s.description}</small>
                </span>
              </label>
            ))}
          </fieldset>
        </fieldset>
        {error && <Problem heading="Key creation not confirmed" error={error} />}
        {error && (
          <p className="mini">
            If the connection dropped, check the key list before trying again. Revoke any key whose
            secret was not received.
          </p>
        )}
        <div className="dialog-foot">
          <button className="btn" type="button" disabled={busy} onClick={close}>
            Cancel
          </button>
          <button className="btn primary" type="submit" disabled={busy || !valid}>
            {busy ? 'Issuing…' : 'Issue key'}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function RevokeKey({ item, close }: { item: KeyInfo; close: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  async function revoke() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await request(`${keysPath}/${encodeURIComponent(item.id)}/revoke`, { method: 'POST' });
      close();
    } catch (err) {
      setError(err as Error);
      setBusy(false);
    }
  }
  return (
    <Dialog title="Revoke integration key?" busy={busy} close={close}>
      <p className="description">
        Workflows using <strong>{item.name}</strong> (<code>{item.prefix}</code>) will lose access
        immediately. This cannot be undone.
      </p>
      {error && <Problem error={error} heading="Revocation not confirmed" />}
      <div className="dialog-foot">
        <button type="button" className="btn" disabled={busy} onClick={close}>
          Cancel
        </button>
        <button type="button" className="btn ic-danger" disabled={busy} onClick={revoke}>
          {busy ? 'Revoking…' : 'Confirm revocation'}
        </button>
      </div>
    </Dialog>
  );
}

type KeyAction = { type: 'issue'; previous?: KeyInfo } | { type: 'revoke'; item: KeyInfo };
function KeyCard({
  item: k,
  active,
  act,
}: {
  item: KeyInfo;
  active: boolean;
  act: (action: KeyAction) => void;
}) {
  return (
    <article className="ic-key" aria-label={k.name}>
      <div className="ic-key-head">
        <div>
          <h4>{k.name}</h4>
          <code>{k.prefix}</code>
        </div>
        <Badge value={k.revoked_at ? 'failed' : active ? 'completed' : 'incomplete'}>
          {k.revoked_at ? 'Revoked' : active ? 'Active' : 'Expired'}
        </Badge>
      </div>
      <ul className="ic-scopes" aria-label="Granted scopes">
        {k.scopes.map((s) => (
          <li key={s}>
            <code>{s}</code>
          </li>
        ))}
      </ul>
      <dl className="ic-facts">
        <div>
          <dt>Created</dt>
          <dd>
            {datetime(k.created_at)} · {k.created_by}
          </dd>
        </div>
        <div>
          <dt>Expires</dt>
          <dd>{datetime(k.expires_at)}</dd>
        </div>
        <div>
          <dt>Last used</dt>
          <dd>{k.last_used_at ? datetime(k.last_used_at) : 'Not used yet'}</dd>
        </div>
        {k.revoked_at && (
          <div>
            <dt>Revoked at</dt>
            <dd>{datetime(k.revoked_at)}</dd>
          </div>
        )}
      </dl>
      {!k.revoked_at && (
        <div className="row-actions">
          <button
            type="button"
            className="btn small"
            onClick={() => act({ type: 'issue', previous: k })}
          >
            Issue replacement
          </button>
          <button type="button" className="btn small" onClick={() => act({ type: 'revoke', item: k })}>
            Revoke
          </button>
        </div>
      )}
    </article>
  );
}

function KeyRegister({
  list,
  refresh,
  page,
  changePage,
  loading,
  error,
}: {
  list: AdminList;
  refresh: () => void;
  page: number;
  changePage: (next?: string) => void;
  loading: boolean;
  error?: Error;
}) {
  const [action, setAction] = useState<KeyAction | null>(null);
  const close = () => {
    setAction(null);
    refresh();
  };
  const inactive = list.keys.slice(list.active_count);
  return (
    <div className="panel-body stack">
      <div className="row-actions">
        <button type="button" className="btn primary" onClick={() => setAction({ type: 'issue' })}>
          <KeyRound size={16} aria-hidden="true" />
          Create key
        </button>
        <span className="mini">
          For rotation, issue and test a replacement before revoking its predecessor.
        </span>
      </div>
      <section className="stack" aria-labelledby="ic-active">
        <h3 id="ic-active">Active keys</h3>
        {list.active_count === 0 && <p>No active keys.</p>}
        {list.keys.slice(0, list.active_count).map((k) => (
          <KeyCard key={k.id} item={k} active act={setAction} />
        ))}
      </section>
      <section className="stack" aria-labelledby="ic-inactive">
        <h3 id="ic-inactive">Inactive key history</h3>
        <div className="row-actions">
          <button
            type="button"
            className="btn small"
            disabled={page === 1 || loading}
            onClick={() => changePage()}
          >
            Previous inactive keys
          </button>
          <span className="mini" aria-live="polite">
            Page {page}
          </span>
          <button
            type="button"
            className="btn small"
            disabled={loading || !!error || !list.next_inactive_cursor}
            onClick={() => list.next_inactive_cursor && changePage(list.next_inactive_cursor)}
          >
            Next inactive keys
          </button>
        </div>
        {error ? (
          <Problem heading="Could not load inactive history" error={error} retry={refresh} />
        ) : loading ? (
          <Loading>Loading inactive keys…</Loading>
        ) : inactive.length ? (
          inactive.map((k) => <KeyCard key={k.id} item={k} active={false} act={setAction} />)
        ) : (
          <p>No inactive keys on this page.</p>
        )}
      </section>
      {action?.type === 'issue' && (
        <IssueKey scopes={list.scope_catalog} previous={action.previous} close={close} />
      )}
      {action?.type === 'revoke' && <RevokeKey item={action.item} close={close} />}
    </div>
  );
}

type AuditEntry = {
  id: number;
  key_id: string;
  at: string;
  actor: string;
  event: string;
  operation: string;
};
function KeyAudit({ keys }: { keys: KeyInfo[] }) {
  const { data, error, mutate, isValidating } = useSWR<{ entries: AuditEntry[] }>(auditPath);
  return (
    <section className="panel" aria-labelledby="ic-audit">
      <div className="panel-head">
        <div>
          <h2 id="ic-audit">Key audit</h2>
          <p>The latest 12 key changes and requests, without request bodies or secrets.</p>
        </div>
        <button className="btn small" disabled={isValidating} onClick={() => void mutate()}>
          Refresh audit
        </button>
      </div>
      {error ? (
        <Problem error={error} retry={() => mutate()} />
      ) : !data ? (
        <Loading>Loading key audit…</Loading>
      ) : !data.entries.length ? (
        <Empty title="No key activity yet">Creating or using a key will add an entry here.</Empty>
      ) : (
        <ul className="ic-log">
          {data.entries.map((entry) => (
            <li key={entry.id}>
              <div>
                <strong>{entry.event}</strong> · <code>{entry.operation}</code>
                <p>
                  {keys.find((k) => k.id === entry.key_id)?.name ?? entry.key_id} · {entry.actor}
                </p>
              </div>
              <time dateTime={entry.at}>{datetime(entry.at)}</time>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

type Delivery = { id: number; document_id: string; stage: string; at: string };
type Feed = { events: Delivery[]; next_cursor: number; has_more: boolean };
function EventPreview() {
  const [after, setAfter] = useState<number | null>(null);
  const feed = useSWR<Feed>(after === null ? null : `${endpoint}/events?after=${after}&limit=10`, {
    revalidateOnFocus: false,
  });
  const ready = useInteractive();
  return (
    <section className="panel" aria-labelledby="ic-events">
      <div className="panel-head">
        <div>
          <h2 id="ic-events">Event feed preview</h2>
          <p>
            Inspect delivery IDs and stages. This preview does not acknowledge events or change any
            workflow’s cursor.
          </p>
        </div>
        {after === null && (
          <button className="btn small" disabled={!ready} onClick={() => setAfter(0)}>
            Preview events
          </button>
        )}
      </div>
      {after !== null && (
        <div className="panel-body stack">
          {feed.error ? (
            <Problem error={feed.error} retry={() => feed.mutate()} />
          ) : !feed.data ? (
            <Loading>Loading events…</Loading>
          ) : (
            <>
              {!feed.data.events.length ? (
                <p>No deliveries after cursor {after}.</p>
              ) : (
                <ol className="ic-log">
                  {feed.data.events.map((event) => (
                    <li key={event.id}>
                      <div>
                        <strong>
                          #{event.id} · {event.stage}
                        </strong>
                        <p>
                          <a href={detailHref(event.document_id)}>{event.document_id}</a>
                        </p>
                      </div>
                      <time dateTime={event.at}>{datetime(event.at)}</time>
                    </li>
                  ))}
                </ol>
              )}
              <div className="row-actions">
                <span>
                  Next cursor: <code>{feed.data.next_cursor}</code>
                </span>
                <button
                  type="button"
                  className="btn small"
                  disabled={feed.isValidating}
                  onClick={() =>
                    feed.data!.next_cursor === after
                      ? void feed.mutate()
                      : setAfter(feed.data!.next_cursor)
                  }
                >
                  {feed.data.has_more ? 'Next page' : 'Check for newer events'}
                </button>
                <button type="button" className="btn small" onClick={() => setAfter(null)}>
                  Close preview
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </section>
  );
}

// Each visit to a cursor owns one cache. Unmounting detaches the previous visit, so a
// delayed refresh cannot overwrite or satisfy a later visit to the same cursor.
const inventoryCache = { provider: () => new Map() };

export function Integrations() {
  const [cursors, setCursors] = useState<string[]>([]);
  const cursor = cursors.at(-1);
  const path = cursor ? `${firstPage}&inactive_cursor=${encodeURIComponent(cursor)}` : firstPage;
  const [previous, setPrevious] = useState<KeyList>();
  function changePage(data: KeyList, next?: string) {
    // Keep the active register usable on a failed history read; never carry old history rows.
    setPrevious(
      data.can_manage
        ? { ...data, keys: data.keys.slice(0, data.active_count), next_inactive_cursor: null }
        : data,
    );
    setCursors((stack) => (next ? [...stack, next] : stack.slice(0, -1)));
  }
  return (
    <div className="integration-center">
      <Heading kicker="Connections / HTTP API" title="Integration Center">
        Give a workflow only the LedgerLens access it needs. No CRM, mailbox or automation platform is
        connected by this page.
      </Heading>
      <div className="stack">
        <SWRConfig key={path} value={inventoryCache}>
          <InventoryPage
            path={path}
            page={cursors.length + 1}
            previous={previous}
            changePage={changePage}
          />
        </SWRConfig>
        <RecipeLibrary />
        <EventPreview />
      </div>
    </div>
  );
}

function InventoryPage({
  path,
  page,
  previous,
  changePage,
}: {
  path: string;
  page: number;
  previous?: KeyList;
  changePage: (data: KeyList, next?: string) => void;
}) {
  const list = useSWR<KeyList>(path, {
    fallbackData: previous,
    // Re-read expiry from the server instead of classifying keys by the browser's clock.
    refreshInterval: (data?: KeyList) => (data?.can_manage && data.active_count ? 30_000 : 0),
  });
  const historyError =
    list.data?.can_manage && list.error instanceof ApiError && ![401, 403].includes(list.error.status)
      ? list.error
      : undefined;
  const { mutate } = useSWRConfig();
  function refresh() {
    void list.mutate();
    if (list.data?.can_manage) void mutate(auditPath);
  }
  return (
    <>
      <ConnectionInfo path={list.data?.base_path} />
      <section className="panel" aria-labelledby="ic-keys">
        <div className="panel-head">
          <div>
            <div className="eyebrow">Machine access</div>
            <h2 id="ic-keys">Integration keys</h2>
            <p>Scoped credentials for incoming API requests.</p>
          </div>
          <button
            type="button"
            className="btn small"
            disabled={list.isValidating || !list.data}
            onClick={refresh}
          >
            <RefreshCw size={15} aria-hidden="true" />
            Refresh keys
          </button>
        </div>
        {list.error && !historyError ? (
          <Problem
            heading="Could not load integration keys"
            error={list.error}
            retry={() => list.mutate()}
          />
        ) : !list.data ? (
          <Loading>Loading integration keys…</Loading>
        ) : list.data.can_manage ? (
          <KeyRegister
            list={list.data}
            refresh={refresh}
            page={page}
            changePage={(next) => {
              if (list.data) changePage(list.data, next);
            }}
            loading={list.isLoading}
            error={historyError}
          />
        ) : (
          <div className="panel-body">
            <strong>Key management is restricted</strong>
            <p>
              Only a designated integration administrator can issue or revoke keys. You can still inspect
              the recipes and the event feed.
            </p>
          </div>
        )}
      </section>
      {!list.error && list.data?.can_manage && <KeyAudit keys={list.data.keys} />}
    </>
  );
}
