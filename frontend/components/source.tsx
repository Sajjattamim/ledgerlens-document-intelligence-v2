'use client';
import { useRef, useState } from 'react';
import useSWR from 'swr';
import { ChevronLeft, ChevronRight, ScanText, Focus } from 'lucide-react';
import { documentUrl } from '@/lib/api';
import type { PageInfo, Proof, SourcePage } from '@/lib/types';
import { Empty, Loading, Problem } from './ui';

export type Citation = { label: string; proof: Proof };
export function Source({
  id,
  pages,
  number,
  select,
  citation,
  view,
  changeView,
}: {
  id: string;
  pages: PageInfo[];
  number: number;
  select: (n: number) => void;
  citation: Citation | null;
  view: 'preview' | 'text';
  changeView: (v: 'preview' | 'text') => void;
}) {
  const current = pages.find((p) => p.number === number);
  const index = pages.findIndex((p) => p === current);
  const base = `${documentUrl(id)}/pages/${number}`;
  const { data, error, mutate } = useSWR<SourcePage>(current ? base : null);
  const previewable = current?.method === 'native' || current?.method === 'ocr';
  // The page endpoint exposes tab-delimited text, not the original row array.
  // Preserve its exact separators instead of guessing cell/row boundaries.
  const sheetText = current?.method === 'csv' || current?.method === 'sheet';
  const preview = view === 'preview' && previewable;
  const quote = citation?.proof.page === number ? citation.proof.quote : '';
  return (
    <section
      className="panel source-panel"
      aria-label="Source evidence"
      id="source-evidence"
      tabIndex={-1}
    >
      <div className="panel-head">
        <div>
          <div className="eyebrow">Source material</div>
          <h2>Source evidence</h2>
        </div>
        <ScanText size={21} />
      </div>
      {current ? (
        <>
          <div className="source-bar">
            <label className="field">
              Page or sheet block
              <select value={number} onChange={(e) => select(Number(e.target.value))}>
                {pages.map((p) => (
                  <option key={p.number} value={p.number}>
                    {p.number} · {p.label}
                  </option>
                ))}
              </select>
            </label>
            <div className="row-actions">
              <button
                className="iconbtn"
                aria-label="Previous page"
                disabled={index <= 0}
                onClick={() => select(pages[index - 1].number)}
              >
                <ChevronLeft />
              </button>
              <button
                className="iconbtn"
                aria-label="Next page"
                disabled={index >= pages.length - 1}
                onClick={() => select(pages[index + 1].number)}
              >
                <ChevronRight />
              </button>
            </div>
          </div>
          <div className="source-modes">
            <span className="mini">
              Method: <b>{current.method}</b>
            </span>
            {previewable && (
              <div className="seg" aria-label="Source display">
                <button aria-pressed={preview} onClick={() => changeView('preview')}>
                  Preview
                </button>
                <button aria-pressed={!preview} onClick={() => changeView('text')}>
                  Page text
                </button>
              </div>
            )}
          </div>
          {citation && citation.proof.page === number && (
            <aside className="citation" aria-label="Selected evidence">
              <div>
                <Focus size={15} />
                <strong>{citation.label}</strong>
                <span>
                  Page {number}
                  {citation.proof.sheet ? ` · ${citation.proof.sheet}` : ''}
                  {citation.proof.cell ? ` · ${citation.proof.cell}` : ''}
                </span>
              </div>
              <blockquote>{citation.proof.quote}</blockquote>
            </aside>
          )}
          {preview ? (
            <Raster
              key={base}
              url={`${base}/preview`}
              label={current.label}
              text={() => changeView('text')}
            />
          ) : error ? (
            <Problem error={error} retry={() => mutate()} />
          ) : data ? (
            <div
              className="text-well"
              tabIndex={sheetText ? 0 : undefined}
              aria-label={sheetText ? 'Scrollable sheet text' : undefined}
              role={sheetText ? 'region' : undefined}
            >
              <div className="paper">
                <div className="paper-heading">
                  <span>{data.label}</span>
                  <span>{data.method}</span>
                </div>
                {sheetText && <p className="sheet-hint">Scroll horizontally for all columns.</p>}
                <pre aria-label="Source text" className={sheetText ? 'sheet-source' : undefined}>
                  {data.text ? <MarkedText text={data.text} quote={quote} /> : 'No text on this page.'}
                </pre>
              </div>
            </div>
          ) : (
            <Loading>Loading page text…</Loading>
          )}
        </>
      ) : (
        <Empty title="No source pages available">
          Source pages appear here as the worker saves them.
        </Empty>
      )}
    </section>
  );
}
function MarkedText({ text, quote }: { text: string; quote: string }) {
  const start = quote ? text.indexOf(quote) : -1;
  return start < 0 ? (
    text
  ) : (
    <>
      {text.slice(0, start)}
      <mark>{quote}</mark>
      {text.slice(start + quote.length)}
    </>
  );
}
function Raster({ url, label, text }: { url: string; label: string; text: () => void }) {
  const [failed, setFailed] = useState(false),
    [loaded, setLoaded] = useState(false);
  const ref = useRef<HTMLImageElement>(null);
  return failed ? (
    <div className="panel-body">
      <p role="alert">The source preview could not be displayed.</p>
      <button className="btn small" onClick={text}>
        Read page text
      </button>
    </div>
  ) : (
    <div className="raster-well">
      {!loaded && <Loading>Loading source image…</Loading>}
      {/* The safe PNG needs the browser's same-origin authorization, not the Next image optimizer. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        ref={ref}
        src={url}
        alt={`Source preview: ${label}`}
        onLoad={() => setLoaded(true)}
        onError={() => setFailed(true)}
      />
    </div>
  );
}
