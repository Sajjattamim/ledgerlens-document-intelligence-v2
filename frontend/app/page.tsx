import Link from 'next/link';
import { ArrowDown, ArrowRight } from 'lucide-react';
import { PublicFrame } from '@/components/public-frame';

const workflow = [
  [
    'Collect the originals',
    'Upload PDFs, image scans or spreadsheet registers in a batch. Follow each file in the document queue; a receipt tells you if an identical file is already on record.',
  ],
  [
    'Read the evidence',
    'Open an extracted field to see its cited PDF page or sheet block. Compare the value with the source quote and, when available, the original cell.',
  ],
  [
    'Review what needs a decision',
    'Check flagged totals and missing values. If a reading needs a correction, record the reason. The original value and the reviewer’s change remain available side by side.',
  ],
  [
    'Reconcile the records',
    'Choose two invoices to compare their fields and amounts. A saved comparison records the revisions you checked and distinguishes a missing value from zero.',
  ],
] as const;

export default function Home() {
  return (
    <PublicFrame>
      <div className="public-hero">
        <section className="public-intro" aria-labelledby="intro-title">
          <p className="public-label">
            <span className="stitch" aria-hidden="true" /> Document intelligence for finance teams
          </p>
          <h1 id="intro-title">
            Trace an invoice total <em>back to its source.</em>
          </h1>
          <p className="public-lead">
            When an invoice and a register disagree, see where each number came from. Compare the
            readings, inspect the evidence and keep a record of the review.
          </p>
          <div className="hero-links">
            <Link className="btn primary" href="/login">
              Sign in to your workspace <ArrowRight size={17} aria-hidden="true" />
            </Link>
            <a href="#workflow">
              Explore the workflow <ArrowDown size={15} aria-hidden="true" />
            </a>
          </div>
        </section>
        <figure className="specimen" aria-labelledby="sample-caption">
          <figcaption id="sample-caption">
            <span className="stitch" aria-hidden="true" /> Public invoice <span>Page 8</span>
          </figcaption>
          <div className="specimen-paper">
            <p className="public-label">Source check / Conference accommodation</p>
            <h2>What makes up the £981.00 total?</h2>
            <dl className="sample-readings">
              <div>
                <dt>
                  Net amount <small>Printed on the invoice</small>
                </dt>
                <dd>£817.50</dd>
              </div>
              <div>
                <dt>
                  VAT <small>Printed on the invoice</small>
                </dt>
                <dd>£163.50</dd>
              </div>
            </dl>
            <p className="sample-note">
              <strong>Invoice total: £981.00</strong> On this invoice the net amount plus VAT agrees with
              the printed total. That checks the arithmetic, not whether it was paid.
            </p>
          </div>
          <p className="sample-caption">
            Figures transcribed from a Dover District Council disclosure, not a private workspace.{' '}
            <a
              href="https://www.dover.gov.uk/Corporate-Information/Freedom-of-Information/Freedom-of-information-Disclosure-Log/Responses/Attachments/FI15749-Spending-at-Local-Government-Conference-2023-and-2024.pdf#page=8"
              target="_blank"
              rel="noopener noreferrer"
            >
              Council disclosure, page 8
            </a>
          </p>
        </figure>
      </div>
      <section id="workflow" className="workflow" aria-labelledby="workflow-title">
        <div className="workflow-heading">
          <p className="public-label">The review workflow</p>
          <h2 id="workflow-title">From intake to reconciliation</h2>
          <p>Seven supported formats</p>
          <ul className="format-list" aria-label="Supported file formats">
            {['PDF', 'JPG', 'PNG', 'TIFF', 'XLSX', 'XLS', 'CSV'].map((format) => (
              <li key={format}>{format}</li>
            ))}
          </ul>
        </div>
        <ol className="workflow-steps">
          {workflow.map(([title, description]) => (
            <li key={title}>
              <div>
                <h3>{title}</h3>
                <p>{description}</p>
              </div>
            </li>
          ))}
        </ol>
      </section>
    </PublicFrame>
  );
}
