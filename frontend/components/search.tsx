'use client';
import Link from 'next/link';
import { useState } from 'react';
import { useInteractive } from '@/lib/interactive';
import useSWR from 'swr';
import { ArrowUpRight, Search } from 'lucide-react';
import { API } from '@/lib/api';
import { detailHref } from '@/lib/display';
import type { SearchResponse } from '@/lib/types';
import { Empty, Heading, Loading, Problem } from './ui';

export function SearchView() {
  const interactive = useInteractive();
  const [q, setQ] = useState(''),
    [mode, setMode] = useState('keyword');
  const [query, setQuery] = useState<{ q: string; mode: string } | null>(null);
  const { data, error, mutate } = useSWR<SearchResponse>(
    query ? `${API}/search?${new URLSearchParams(query)}` : null,
    { shouldRetryOnError: false },
  );
  function submit() {
    const term = q.trim();
    if (!term) return;
    if (term === query?.q && mode === query.mode) void mutate();
    else setQuery({ q: term, mode });
  }
  return (
    <>
      <Heading kicker="Document retrieval" title="Search">
        Find the page behind an invoice number, supplier or description.
      </Heading>
      <section className="panel">
        <form
          className="search-form"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <label className="field">
            Search terms
            <input
              type="search"
              disabled={!interactive}
              placeholder="Invoice number, supplier or phrase"
              required
              maxLength={300}
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </label>
          <label className="field">
            Search mode
            <select disabled={!interactive} value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="keyword">Keyword</option>
              <option value="semantic">Semantic</option>
              <option value="hybrid">Hybrid</option>
            </select>
          </label>
          <button className="btn primary" disabled={!q.trim()}>
            <Search size={16} />
            Search pages
          </button>
        </form>
        <div className="search-hint">
          Keyword looks for terms on the page. Semantic searches by meaning. Hybrid combines both when
          available.
        </div>
      </section>
      <section className="panel" aria-label="Search results">
        <div className="panel-head">
          <div>
            <div className="eyebrow">Source index</div>
            <h2>{query ? `Results for “${query.q}”` : 'Search results'}</h2>
          </div>
          {data && (
            <div className="engine">
              Engine: <code>{data.engine}</code>
            </div>
          )}
        </div>
        {!query ? (
          <Empty title="Search the document index">
            Enter a phrase or an exact identifier to look across processed pages.
          </Empty>
        ) : (
          <>
            {error && <Problem error={error} retry={() => mutate()} heading="Search unavailable" />}
            {!data && !error && <Loading>Searching pages…</Loading>}
            {data &&
              (data.results.length ? (
                <>
                  <div className="result-caption">
                    {data.results.length} matching {data.results.length === 1 ? 'page' : 'pages'}{' '}
                    returned
                  </div>
                  <ol className="results">
                    {data.results.map((r, idx) => (
                      <li key={`${r.document_id}:${r.page}:${idx}`}>
                        <span className="rank">{String(idx + 1).padStart(2, '0')}</span>
                        <div>
                          <Link href={`${detailHref(r.document_id)}?page=${r.page}`}>
                            {r.filename}
                            <ArrowUpRight size={15} />
                          </Link>
                          <p>{r.snippet}</p>
                          <div className="mini">
                            Page {r.page} · {r.label} · Score{' '}
                            <code>{Number(r.score.toPrecision(5))}</code>
                          </div>
                        </div>
                      </li>
                    ))}
                  </ol>
                </>
              ) : (
                <Empty title="No matching pages">
                  Try another term or search mode. Only completed documents are searched.
                </Empty>
              ))}
          </>
        )}
      </section>
    </>
  );
}
