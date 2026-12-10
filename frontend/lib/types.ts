export const statuses = ['queued', 'processing', 'completed', 'failed'] as const;
export type Status = (typeof statuses)[number];
export interface Doc {
  id: string;
  filename: string;
  format: string;
  status: Status;
  stage: string;
  pages_done: number;
  invoice_count: number;
  needs_review: boolean;
  created_at: string;
  error: string | null;
  bytes: number;
  attempts: number;
}
export interface Queue {
  documents: Doc[];
  total: number;
  summary: Record<Status | 'total' | 'needs_review', number>;
}
export interface UploadResult {
  documents: (Doc & { duplicate: boolean })[];
}
export const fieldLabels = {
  invoice_number: 'Invoice number',
  invoice_date: 'Invoice date',
  due_date: 'Due date',
  supplier_name: 'Supplier name',
  customer_name: 'Customer name',
  currency: 'Currency',
  subtotal: 'Subtotal',
  tax: 'Tax',
  total: 'Total',
} as const;
export type Field = keyof typeof fieldLabels;
export type Fields = Record<Field, string | null>;
export interface Proof {
  page: number;
  quote: string;
  cell?: string;
  sheet?: string;
  row?: number;
  column?: number | string;
}
export interface Revision {
  at: string;
  actor: string;
  reason: string;
  before: Partial<Fields>;
  after: Partial<Fields>;
  version: number;
}
export interface Invoice {
  id: string;
  document_id: string;
  fields: Fields;
  original_fields?: Fields;
  line_items: Record<string, unknown>[];
  evidence: Partial<Record<Field, Proof>>;
  issues: { code: string; field: string; message: string }[];
  first_page: number;
  last_page: number;
  method: string;
  version: number;
  history?: Revision[];
  payment_portal?: { provider: string; url: string } | null;
}
export interface PageInfo {
  number: number;
  label: string;
  method: string;
}
export interface SourcePage extends PageInfo {
  text: string;
}
export interface EventEntry {
  at: string;
  stage: string;
  message: string;
}
export interface DocumentDetail extends Doc {
  invoices: Invoice[];
  pages: PageInfo[];
  events: EventEntry[];
}
export interface SearchResult {
  document_id: string;
  filename: string;
  page: number;
  label: string;
  snippet: string;
  score: number;
}
export interface SearchResponse {
  engine: string;
  results: SearchResult[];
}
export interface Comparison {
  status: 'match' | 'mismatch' | 'incomplete';
  rows: {
    field: Field;
    left: string | null;
    right: string | null;
    status: 'match' | 'mismatch' | 'missing';
    delta: string | null;
  }[];
}
