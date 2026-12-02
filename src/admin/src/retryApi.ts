import { ApiError, jobStatuses } from './api'
import type { AdminApi, DataJob, JobStatus } from './api'
export type RetryMode = 'full' | 'welfare_only'
export type RetryOptions = { enabled: boolean; worker_online: boolean; busy: boolean; modes: RetryMode[]; retryable_steps: string[]; steps_by_mode: Partial<Record<RetryMode,string[]>>; message: string }
export type RetryCommand = { request_id: string; mode: RetryMode; note?: string }
export type RetryReceipt = { request_id: string; source_job_id: string; root_job_id: string; mode: RetryMode; note: string | null; actor_id: string | null; created_at: string; job: DataJob }
export type RetryPage = { items: RetryReceipt[]; total: number; limit: number; offset: number }
const root = '/api/v1/admin/data-jobs'
const modes = ['full','welfare_only']
const invalid = () => new ApiError(0,'재시도 응답을 확인하지 못했습니다. 전송 결과를 조회해 주세요.',true)
function object(v: unknown): Record<string,unknown> { if (!v || typeof v !== 'object' || Array.isArray(v)) throw invalid(); return v as Record<string,unknown> }
function text(v: unknown): string { if (typeof v !== 'string') throw invalid(); return v }
function id(v: unknown) { const s = text(v); if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s)) throw invalid(); return s }
function natural(v: unknown): number { if (typeof v !== 'number' || !Number.isSafeInteger(v) || v < 0) throw invalid(); return v }
function stamp(v: unknown) { const s = text(v); if (!/(Z|[+-]\d{2}:\d{2})$/.test(s) || !Number.isFinite(Date.parse(s))) throw invalid(); return s }
function strings(v: unknown) { if (!Array.isArray(v) || !v.every(x => typeof x === 'string')) throw invalid(); return v as string[] }
function receipt(v: unknown): RetryReceipt {
  const r = object(v); const j = object(r.job)
  if (!modes.includes(text(r.mode)) || !jobStatuses.includes(j.status as JobStatus) || j.kind !== 'public_data_daily') throw invalid()
  return { request_id: id(r.request_id), source_job_id: id(r.source_job_id), root_job_id: id(r.root_job_id), mode: r.mode as RetryMode, note: r.note === null ? null : text(r.note), actor_id: r.actor_id === null ? null : id(r.actor_id), created_at: stamp(r.created_at), job: { id: id(j.id), status: j.status as JobStatus, attempts: natural(j.attempts), created_at: stamp(j.created_at), next_run_at: stamp(j.next_run_at), started_at: j.started_at === null ? null : stamp(j.started_at), finished_at: j.finished_at === null ? null : stamp(j.finished_at), error_code: j.error_code === null ? null : text(j.error_code) } }
}
export function createRetryApi(api: Pick<AdminApi,'requestJson'>,token: string) {
  async function request(path: string,method = 'GET',body?: unknown,signal?: AbortSignal) { return object(await api.requestJson<unknown>(path,{ method,signal,headers: { Authorization: `Bearer ${token}`,...(body === undefined ? {} : { 'Content-Type':'application/json' }) },...(body === undefined ? {} : { body: JSON.stringify(body) }) })).data }
  return {
    async options(signal?: AbortSignal): Promise<RetryOptions> {
      const r = object(await request(`${root}/retry-options`,'GET',undefined,signal))
      for (const name of ['enabled','worker_online','busy']) if (typeof r[name] !== 'boolean') throw invalid()
      const allowed = strings(r.modes); if (!allowed.every(m => modes.includes(m))) throw invalid()
      const stepMap = object(r.steps_by_mode)
      return { enabled:r.enabled as boolean,worker_online:r.worker_online as boolean,busy:r.busy as boolean,modes:allowed as RetryMode[],retryable_steps:strings(r.retryable_steps),steps_by_mode:Object.fromEntries(allowed.map(m => [m,strings(stepMap[m])])),message:text(r.message) }
    },
    async submit(jobId: string,body: RetryCommand,signal?: AbortSignal) { id(body.request_id); if (!modes.includes(body.mode)) throw invalid(); return receipt(await request(`${root}/${id(jobId)}/retry`,'POST',body,signal)) },
    async read(requestId: string,signal?: AbortSignal) { return receipt(await request(`${root}/retry-requests/${id(requestId)}`,'GET',undefined,signal)) },
    async history(jobId: string,offset = 0,signal?: AbortSignal): Promise<RetryPage> { const r = object(await request(`${root}/${id(jobId)}/retries?limit=20&offset=${offset}`,'GET',undefined,signal)); if (!Array.isArray(r.items) || natural(r.limit) === 0) throw invalid(); return { items:r.items.map(receipt),total:natural(r.total),limit:natural(r.limit),offset:natural(r.offset) } },
  }
}
