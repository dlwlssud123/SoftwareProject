import { ApiError } from './api'
import type { AdminApi } from './api'

export const qualityKinds = ['recipe', 'food', 'welfare'] as const
export type QualityKind = typeof qualityKinds[number]
export type ReviewState = 'pending' | 'reviewed' | 'needs_correction'
export type QualityReview = { id: string; version: number; status: Exclude<ReviewState, 'pending'>; note: string; actor_id: string | null; created_at: string }
export type QualityItem = { kind: QualityKind; id: string; revision_id: string; title: string; provider: string; source_id: string; quality_status: string; issues: unknown[]; review: QualityReview | null }
export type QualityDetail = QualityItem & { content: Record<string, unknown> }
export type QualityPage<T> = { items: T[]; total: number; limit: number; offset: number }
export type QualityFilter = { kind: QualityKind; q?: string; issues_only: boolean; review_status?: ReviewState; offset: number }
const root = '/api/v1/admin/data-quality'
const invalid = () => new ApiError(0, '품질 검토 응답을 확인하지 못했습니다. 다시 조회해 주세요.', true)
function object(value: unknown): Record<string, unknown> { if (!value || typeof value !== 'object' || Array.isArray(value)) throw invalid(); return value as Record<string, unknown> }
function text(value: unknown): string { if (typeof value !== 'string') throw invalid(); return value }
function id(value: unknown): string { const v = text(value); if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v)) throw invalid(); return v }
function natural(value: unknown): number { if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw invalid(); return value }
function review(value: unknown): QualityReview {
  const r = object(value); const status = text(r.status)
  const stamp = text(r.created_at)
  if (!['reviewed', 'needs_correction'].includes(status) || natural(r.version) < 1 || !/(Z|[+-]\d{2}:\d{2})$/.test(stamp) || !Number.isFinite(Date.parse(stamp))) throw invalid()
  return { id: id(r.id), version: natural(r.version), status: status as QualityReview['status'], note: text(r.note), actor_id: r.actor_id === null ? null : id(r.actor_id), created_at: stamp }
}
function item(value: unknown): QualityItem {
  const r = object(value)
  if (!qualityKinds.includes(r.kind as QualityKind) || !Array.isArray(r.issues)) throw invalid()
  return { kind: r.kind as QualityKind, id: id(r.id), revision_id: id(r.revision_id), title: text(r.title), provider: text(r.provider), source_id: text(r.source_id), quality_status: text(r.quality_status), issues: r.issues, review: r.review === null ? null : review(r.review) }
}
function detail(value: unknown): QualityDetail { const r = object(value); return { ...item(r), content: object(r.content) } }
function page<T>(value: unknown, parse: (v: unknown) => T): QualityPage<T> { const r = object(value); if (!Array.isArray(r.items) || natural(r.limit) === 0) throw invalid(); return { items: r.items.map(parse), total: natural(r.total), offset: natural(r.offset), limit: natural(r.limit) } }

export function createQualityApi(api: Pick<AdminApi, 'requestJson'>, token: string) {
  async function request(path: string, method = 'GET', body?: unknown, signal?: AbortSignal) {
    return object(await api.requestJson<unknown>(path, { method, signal, headers: { Authorization: `Bearer ${token}`, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) }, ...(body === undefined ? {} : { body: JSON.stringify(body) }) })).data
  }
  function path(kind: QualityKind, key: string) { if (!qualityKinds.includes(kind)) throw invalid(); return `${root}/${kind}/${id(key)}` }
  return {
    async list(filter: QualityFilter, signal?: AbortSignal) {
      const query = new URLSearchParams({ kind: filter.kind, issues_only: String(filter.issues_only), offset: String(filter.offset), limit: '20' })
      if (filter.q?.trim()) query.set('q', filter.q.trim())
      if (filter.review_status) query.set('review_status', filter.review_status)
      return page(await request(`${root}?${query}`, 'GET', undefined, signal), item)
    },
    async get(kind: QualityKind, key: string, signal?: AbortSignal) { return detail(await request(path(kind, key), 'GET', undefined, signal)) },
    async save(row: QualityDetail, status: QualityReview['status'], note: string, signal?: AbortSignal) {
      return detail(await request(`${path(row.kind, row.id)}/reviews`, 'POST', { expected_revision_id: row.revision_id, expected_review_version: row.review?.version ?? 0, status, note: note.trim() }, signal))
    },
    async history(row: QualityDetail, offset: number, signal?: AbortSignal) { return page(await request(`${path(row.kind, row.id)}/reviews?revision_id=${id(row.revision_id)}&limit=20&offset=${offset}`, 'GET', undefined, signal), review) },
  }
}
