import { ApiError } from './api'
import type { AdminApi } from './api'
export type SourceKind = 'facility' | 'seasonal'
export const sourceStatuses = ['inherited', 'review', 'approved', 'published', 'rejected', 'hidden'] as const
export const sourceActions = ['submit', 'approve', 'reject', 'publish', 'unpublish'] as const
export type SourceStatus = typeof sourceStatuses[number]
export type SourceAction = typeof sourceActions[number]
export type SourceItem = { kind: SourceKind; id: string; name: string; source_url: string; checked_on: string; fingerprint: string; version: number; status: SourceStatus; source_eligible: boolean; is_published: boolean; needs_review: boolean }
export type SourceDetail = SourceItem & { content: Record<string, unknown>; actions: SourceAction[] }
export type SourceEvent = { id: string; version: number; action: SourceAction | 'source_refresh'; actor_id: string | null; note: string | null; created_at: string; before_state: Record<string, unknown> | null; after_state: Record<string, unknown> }
export type SourcePage<T> = { items: T[]; total: number; limit: number; offset: number }
export type SourceFilter = { kind: SourceKind; status?: SourceStatus; q?: string; offset: number }
const root = '/api/v1/admin/source-contents'
const invalid = () => new ApiError(0, '검수 자료의 응답을 확인하지 못했습니다. 다시 조회해 주세요.', true)
function object(v: unknown): Record<string, unknown> { if (!v || typeof v !== 'object' || Array.isArray(v)) throw invalid(); return v as Record<string, unknown> }
function text(v: unknown): string { if (typeof v !== 'string') throw invalid(); return v }
function id(v: unknown) { const s = text(v); if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s)) throw invalid(); return s }
function natural(v: unknown): number { if (typeof v !== 'number' || !Number.isSafeInteger(v) || v < 0) throw invalid(); return v }
function item(v: unknown): SourceItem {
  const r = object(v)
  if (!['facility', 'seasonal'].includes(text(r.kind)) || !sourceStatuses.includes(r.status as SourceStatus) || !/^[0-9a-f]{64}$/.test(text(r.fingerprint)) || !/^\d{4}-\d{2}-\d{2}$/.test(text(r.checked_on))) throw invalid()
  for (const k of ['source_eligible', 'is_published', 'needs_review']) if (typeof r[k] !== 'boolean') throw invalid()
  return { kind: r.kind as SourceKind, id: id(r.id), name: text(r.name), source_url: text(r.source_url), checked_on: text(r.checked_on), fingerprint: text(r.fingerprint), version: natural(r.version), status: r.status as SourceStatus, source_eligible: r.source_eligible as boolean, is_published: r.is_published as boolean, needs_review: r.needs_review as boolean }
}
function detail(v: unknown): SourceDetail { const r = object(v); if (!Array.isArray(r.actions) || !r.actions.every(a => sourceActions.includes(a as SourceAction))) throw invalid(); return { ...item(r), content: object(r.content), actions: r.actions as SourceAction[] } }
function event(v: unknown): SourceEvent { const r = object(v); if (![...sourceActions, 'source_refresh'].includes(text(r.action)) || !/(Z|[+-]\d{2}:\d{2})$/.test(text(r.created_at)) || !Number.isFinite(Date.parse(text(r.created_at)))) throw invalid(); return { id: id(r.id), version: natural(r.version), action: r.action as SourceEvent['action'], actor_id: r.actor_id === null ? null : id(r.actor_id), note: r.note === null ? null : text(r.note), created_at: text(r.created_at), before_state: r.before_state === null ? null : object(r.before_state), after_state: object(r.after_state) } }
function page<T>(v: unknown, parse: (v: unknown) => T): SourcePage<T> { const r = object(v); if (!Array.isArray(r.items) || natural(r.limit) === 0) throw invalid(); return { items: r.items.map(parse), total: natural(r.total), offset: natural(r.offset), limit: natural(r.limit) } }
export function createSourceApi(api: Pick<AdminApi, 'requestJson'>, token: string) {
  async function request(path: string, method = 'GET', body?: unknown, signal?: AbortSignal) { return object(await api.requestJson<unknown>(path, { method, signal, headers: { Authorization: `Bearer ${token}`, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) }, ...(body === undefined ? {} : { body: JSON.stringify(body) }) })).data }
  function path(kind: SourceKind, key: string) { if (!['facility', 'seasonal'].includes(kind)) throw invalid(); return `${root}/${kind}/${id(key)}` }
  return {
    async list(filter: SourceFilter, signal?: AbortSignal) { const q = new URLSearchParams({ kind: filter.kind, offset: String(filter.offset), limit: '20' }); if (filter.q?.trim()) q.set('q',filter.q.trim()); if (filter.status) q.set('status',filter.status); return page(await request(`${root}?${q}`, 'GET', undefined, signal),item) },
    async get(kind: SourceKind, key: string, signal?: AbortSignal) { return detail(await request(path(kind,key), 'GET', undefined, signal)) },
    async action(row: SourceDetail, action: SourceAction, note: string, signal?: AbortSignal) { return detail(await request(`${path(row.kind,row.id)}/actions`, 'POST', { action, expected_version: row.version, expected_fingerprint: row.fingerprint, ...(note.trim() ? { note: note.trim() } : {}) },signal)) },
    async audit(row: SourceDetail, offset: number, signal?: AbortSignal) { return page(await request(`${path(row.kind,row.id)}/audit?limit=20&offset=${offset}`, 'GET', undefined, signal),event) },
  }
}
