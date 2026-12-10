import { fieldLabels, type Field } from './types';
export const titleCase = (s: string) => s.replace(/[_-]/g, ' ').replace(/^./, (c) => c.toUpperCase());
export const label = (k: string) =>
  Object.hasOwn(fieldLabels, k) ? fieldLabels[k as Field] : titleCase(k);
const dt = new Intl.DateTimeFormat('en-GB', {
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
  timeZone: 'UTC',
});
export function datetime(value: string) {
  const d = new Date(value);
  return Number.isNaN(+d) ? value : `${dt.format(d)} UTC`;
}
export function bytes(n: number) {
  return n >= 1048576
    ? `${(n / 1048576).toFixed(1)} MiB`
    : n >= 1024
      ? `${(n / 1024).toFixed(1)} KiB`
      : `${n} B`;
}
export const positiveInt = (v: string | undefined, fallback = 1) =>
  v && /^[1-9]\d{0,7}$/.test(v) ? Number(v) : fallback;
export const detailHref = (id: string) => `/documents/${encodeURIComponent(id)}`;
