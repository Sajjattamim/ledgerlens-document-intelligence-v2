import 'server-only';
import { cookies } from 'next/headers';

const sessionCookie = '__Host-ledgerlens_session';
const endpoint = '/api/v1/evaluation/training';
const downloadUrl = `${endpoint}/download`;
const filename = 'ledgerlens-training-v1.zip';

const positiveInt = (v: unknown): v is number =>
  typeof v === 'number' && Number.isSafeInteger(v) && v > 0;

// The API checks the live browser session, admin designation and published bytes.
// A cookie is only an input to that check, never evidence of a role. Do not forward
// Basic credentials, arbitrary headers, the response body, or a supplied destination.
export async function readTrainingPackage() {
  const cookie = (await cookies()).get(sessionCookie)?.value;
  if (!cookie) return { status: 'forbidden' } as const;
  try {
    const response = await fetch(`${process.env.LEDGERLENS_REWRITE_ORIGIN}${endpoint}`, {
      headers: { Cookie: `${sessionCookie}=${encodeURIComponent(cookie)}`, Accept: 'application/json' },
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(5000),
    });
    if (response.status === 401) return { status: 'signed-out' } as const;
    if (response.status === 403) return { status: 'forbidden' } as const;
    if (response.status === 200) {
      const dto = await response.json();
      if (
        dto?.dataset === 'synthetic-role-selection-v1' &&
        dto.model_trained === false &&
        dto.package === filename &&
        dto.download_url === downloadUrl &&
        typeof dto.sha256 === 'string' &&
        /^[0-9a-f]{64}$/.test(dto.sha256) &&
        positiveInt(dto.bytes) &&
        dto.bytes <= 2 * 1024 * 1024 &&
        positiveInt(dto.splits?.train) &&
        positiveInt(dto.splits.validation) &&
        positiveInt(dto.splits.test)
      ) {
        const { train, validation, test } = dto.splits;
        return {
          status: 'ready',
          filename,
          downloadUrl,
          bytes: dto.bytes,
          sha256: dto.sha256,
          splits: { train, validation, test },
        } as const;
      }
    }
  } catch {
    // No package details, cached result or fallback download on verification failure.
  }
  return { status: 'unavailable' } as const;
}
