// Label service (FastAPI, services/labels) behind /labels-api: the same JWT as CakeERP.
// Jobs, files and decisions come from its OpenAPI contract (labels-schema.d.ts, `make api-types`);
// the result of a check is free-form JSON in the contract, so its shapes are described here by hand.
import { useQuery } from '@tanstack/react-query';
import { service } from './client';
import type { components } from './labels-schema';

export const labels = service('/labels-api');

type S = components['schemas'];
export type JobBrief = S['JobBrief'];
export type JobFile = S['JobFileOut'];
export type JobPage = S['JobPage'];
export type Meta = S['MetaOut'];
export type JobKind = JobBrief['kind'];
export type Decision = S['DecisionIn']['action'];
/** What to change in a repeated check: rotation and/or the region (fractions of the rotated layout). */
export type RerunChanges = S['RerunIn'];

/** Characters of a text with the wrong ones marked: [text, wrong?]. */
export type Diff = Array<[string, boolean]>;

export interface Issue {
  index: number;
  kind: string;
  kind_title: string;
  severity: 'critical' | 'warning' | 'info';
  severity_title: string;
  expected: string;
  actual: string;
  message: string;
  bbox: [number, number, number, number] | null;
  paragraph: number | null;
  token_keys: Array<[number, number]>;
  dismissed: boolean;
  dismiss_reason: string;
  dismissed_by: string;
  decidable: boolean;
  decided: boolean;
  expected_diff: Diff;
  actual_diff: Diff;
}

export interface RefParagraph {
  index: number;
  source: string;
  tokens: Array<{ index: number; text: string; bold: boolean; glued: boolean; doubtful: boolean }>;
}

export interface AuditStats {
  ref_tokens: number;
  matched_tokens: number;
  match_ratio: number;
  critical: number;
  warning: number;
  info: number;
  bold_ok: number;
  bold_bad: number;
  review: number;
  number_bad: number;
  unread: number;
  mean_conf: number;
  bold_reliable: boolean;
}

export interface AuditResult {
  product: string;
  verdict: string;
  verdict_title: string;
  verdict_sentence: string;
  stats: AuditStats;
  issues: Issue[];
  notes: string[];
  image_size: [number, number];
  /** Quarter turns clockwise the layout was read with (0–3). */
  quarter_turns?: number;
  preview_scale: number;
  reference_kind: string;
  reference_warnings: string[];
  reference: RefParagraph[];
  elapsed_s: number;
  checked_by: string;
  /** Rows with the green mark «this is an error» (for the Word with marked rows only). */
  marked?: number[];
}

export interface BatchLine {
  job: number;
  name: string;
  layout: string;
  reference: string;
  verdict: string;
  verdict_title: string;
  critical: number | null;
  warning: number | null;
  match_ratio: number | null;
}

export interface BatchResult {
  lines: BatchLine[];
  notes: string[];
}

/** A changed place of a layout-to-layout pair: text, image, other graphics, colour or line. */
export interface LayoutRegion {
  kind: string;
  box: [number, number, number, number];
  box_mm: number[];
}

export interface LayoutPair {
  original: string;
  layout: string;
  verdict: string;
  text_ok: boolean;
  barcodes_ok: boolean;
  images_changed: boolean;
  size_match: boolean;
  original_size_mm: [number, number];
  layout_size_mm: [number, number];
  summary: Array<{ state: string; title: string; detail: string }>;
  regions: LayoutRegion[];
  /** Page size of the original in pixels (the boxes are in it); absent in older results. */
  page_px?: [number, number];
  /** The checker's decisions by region index: «Помилка» / «Не помилка». */
  decisions?: Record<string, { decision: 'error' | 'ok'; reason: string; by: string; at: string }>;
  barcodes_before: Array<{ code: string; kind: string; valid: boolean }>;
  barcodes_after: Array<{ code: string; kind: string; valid: boolean }>;
  notes: string[];
  preview_scale: number;
  /** Share of the page that did not change, %, for text and images (absent in older results). */
  similarity?: Similarity;
  /** ok «Збігається», review «Є зміни — перевірте», fail «Суттєва розбіжність» (another barcode only). */
  level?: 'ok' | 'review' | 'fail';
  level_title?: string;
  /** Why this verdict, in words. */
  level_reason?: string;
  /** What changed: the important (text, barcode, size, pictures) and the minor (colours, lines). */
  headline?: { main: string[]; minor: string[] };
}

export interface LayoutResult {
  pairs: LayoutPair[];
  notes: string[];
}

export interface Finding {
  kind: string;
  kind_title: string;
  text: string;
  message: string;
  paragraph: number | null;
}

export interface ReferenceResult {
  name: string;
  kind: string;
  warnings: string[];
  paragraphs: RefParagraph[];
  findings: Finding[];
  summary: string;
  changes: Array<{ kind: string; title: string; before: string; after: string; flags: string[] }> | null;
  new_name?: string;
  new_findings?: Finding[];
}

export interface TranslateResult {
  language: string;
  language_name: string;
  quality: number | null;
  quality_title: string;
  blocks: Array<{
    section: string;
    section_title: string;
    original: string;
    translated: string;
    quality: number | null;
    quality_title: string;
  }>;
  notes: string[];
}

/** A job with its result; `result` is typed by the job's kind where it is read. */
export type JobDetail = Omit<S['JobDetail'], 'result'> & { result: Record<string, unknown> | null };

/** How much of a layout stayed the same, %: text and images separately. */
export type Similarity = { text: number; images: number };

export const isRunning = (job: { status: string }) => job.status === 'queued' || job.status === 'running';

export const useLabelsMeta = () =>
  useQuery({
    queryKey: ['labels', 'meta'],
    queryFn: () => labels.json<Meta>('/meta'),
    staleTime: 300_000,
    retry: 1,
    // Поки сервер завантажує моделі перекладу — оновлюємо стан щохвилини.
    refetchInterval: (query) => (query.state.data?.translation_preparing ? 60_000 : false),
  });

/** A job, polled every 1.5 s while it is queued or running. */
export const useLabelJob = (id: number | null) =>
  useQuery({
    queryKey: ['labels', 'job', id],
    queryFn: () => labels.json<JobDetail>(`/jobs/${id}`),
    enabled: id !== null,
    refetchInterval: (q) => (q.state.data && isRunning(q.state.data) ? 1500 : false),
  });

export const useLabelJobs = (params: { kind?: string; page: number; pageSize: number }) =>
  useQuery({
    queryKey: ['labels', 'jobs', params],
    queryFn: () => {
      const q = new URLSearchParams({ page: String(params.page), page_size: String(params.pageSize) });
      if (params.kind) q.set('kind', params.kind);
      return labels.json<JobPage>(`/jobs?${q.toString()}`);
    },
    refetchInterval: (q) => (q.state.data?.results.some(isRunning) ? 3000 : false),
  });

/** Sends a multipart form to the service and returns the queued job. */
export const submitJob = (path: string, form: FormData) => labels.json<JobDetail>(path, { method: 'POST', body: form });

export const fileUrl = (job: number, file: number) => `/jobs/${job}/files/${file}`;
