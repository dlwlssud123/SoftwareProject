import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, jobStatusLabels } from '../api'
import type { DataJob } from '../api'
import { createRetryApi } from '../retryApi'
import type { RetryCommand, RetryMode, RetryOptions, RetryPage, RetryReceipt } from '../retryApi'
import type { AdminConnection } from './AccessBoundary'
const modeLabels = { welfare_only: '복지 자료 재수집·적재', full: '전체 공공데이터 재수집·적재' }
const time = new Intl.DateTimeFormat('ko-KR',{ timeZone:'Asia/Seoul',dateStyle:'medium',timeStyle:'short' })
function message(e: unknown) { return e instanceof ApiError ? e.message : '재시도를 확인하지 못했습니다.' }

export default function DataRetryPanel({ connection,job,options,onDirty,onChanged,onClose }: { connection:AdminConnection; job:DataJob; options:RetryOptions; onDirty:(v:boolean)=>void; onChanged:()=>void; onClose:()=>void }) {
  const api = useMemo(() => createRetryApi(connection.api,connection.session.token),[connection.api,connection.session.token])
  const allowed = options.modes.filter(m => options.steps_by_mode[m]?.includes(job.error_code ?? ''))
  const [mode,setMode] = useState<RetryMode>(allowed[0] ?? 'welfare_only')
  const [note,setNote] = useState('')
  const [attempt,setAttempt] = useState<RetryCommand | null>(null)
  const [result,setResult] = useState<RetryReceipt | null>(null)
  const [blocked,setBlocked] = useState(false)
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  const [offset,setOffset] = useState(0)
  const [refresh,setRefresh] = useState(0)
  const [history,setHistory] = useState<{ data?:RetryPage; error?:string }>({})
  const mutation = useRef<AbortController | null>(null)
  const sending = useRef(false)
  const { session,invalidate } = connection
  useEffect(() => () => mutation.current?.abort(),[])
  useEffect(() => { onDirty(!result && (note.trim().length > 0 || attempt !== null)); return () => onDirty(false) },[note,attempt,result,onDirty])
  useEffect(() => {
    const controller = new AbortController()
    api.history(job.id,offset,controller.signal).then(data => { if (!controller.signal.aborted) setHistory({ data }) }).catch((e:unknown) => { if (controller.signal.aborted) return; if (e instanceof ApiError && [401,403].includes(e.status)) { invalidate(session.token,e.message); return }; setHistory({ error:message(e) }) })
    return () => controller.abort()
  },[api,job.id,offset,refresh,invalidate,session.token])
  async function perform(readOnly:boolean) {
    if (sending.current || (!readOnly && (blocked || !options.enabled || !options.worker_online || options.busy || !allowed.includes(mode)))) return
    if (!readOnly && !attempt && !window.confirm(`${modeLabels[mode]}를 요청할까요? 선택한 범위 전체를 다시 수집·검증합니다. 원래 실패 기록은 보존합니다. 검색 인덱스 재구축은 포함하지 않습니다.`)) return
    const body = attempt ?? { request_id:crypto.randomUUID(),mode,...(note.trim() ? { note:note.trim() } : {}) }
    if (readOnly && !attempt) return
    setAttempt(body); sending.current = true; setBusy(true); setError(''); setNotice('')
    const controller = mutation.current = new AbortController()
    try {
      const receipt = readOnly ? await api.read(body.request_id,controller.signal) : await api.submit(job.id,body,controller.signal)
      if (controller.signal.aborted) return
      setResult(receipt); setNote(''); setBlocked(false); setNotice('재시도 요청을 확인했습니다. 아래 새 작업의 처리 상태를 확인해 주세요.'); setHistory({}); setOffset(0); setRefresh(n=>n+1); onChanged()
    } catch(e) {
      if (controller.signal.aborted) return
      if (e instanceof ApiError && [401,403].includes(e.status)) { invalidate(session.token,e.message); return }
      if (readOnly && e instanceof ApiError && e.status === 404) { setBlocked(false); setNotice('아직 이 요청이 확인되지 않습니다. 같은 요청 번호와 범위로 다시 전송할 수 있습니다.'); onChanged() }
      else { setBlocked(true); setError(`${message(e)} 전송 결과를 먼저 확인해 주세요. 자동으로 다시 보내지 않습니다.`) }
    } finally { if (!controller.signal.aborted) { sending.current = false; setBusy(false) } }
  }
  function reload() { setHistory({}); setRefresh(n=>n+1); onChanged(); if (attempt) void perform(true) }
  return <section className="card guide-editor" aria-labelledby="data-retry-title">
    <div className="guide-toolbar"><h3 id="data-retry-title">실패한 수집 재시도</h3><button className="secondary-button" disabled={busy} onClick={onClose}>재시도 닫기</button></div>
    <p>원래 작업 <code>{job.id}</code> · 실패 단계 {job.error_code ?? '확인되지 않음'}</p>
    <p>선택한 범위 전체를 다시 수집·적재·검증합니다. 원래 실패 기록은 보존하며 검색 인덱스 재구축은 별도입니다.</p>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {!result && <div className="guide-form"><label>재수집 범위<select disabled={busy || attempt !== null} value={mode} onChange={e=>setMode(e.target.value as RetryMode)}>{allowed.map(m=><option key={m} value={m}>{modeLabels[m]}</option>)}</select></label>
      <label>재시도 확인 메모<textarea value={note} maxLength={500} disabled={busy || attempt !== null} onChange={e=>setNote(e.target.value)} placeholder="운영 확인 내용만 적어 주세요. 개인정보·인증 키는 적지 마세요." /></label>
      <div className="guide-actions"><button className="retry-button" disabled={busy || blocked || !options.enabled || !options.worker_online || options.busy || !allowed.includes(mode)} onClick={()=>void perform(false)}>{busy ? '처리 확인 중…' : attempt ? '동일 요청 다시 전송' : '재수집 요청'}</button>
      {attempt && <button className="secondary-button" disabled={busy} onClick={()=>void perform(true)}>전송 결과 확인</button>}</div></div>}
    {result && <p role="status" aria-label="재시도 처리 상태">새 작업 <code>{result.job.id}</code> · {modeLabels[result.mode]} · {jobStatusLabels[result.job.status]}{result.job.error_code ? ` · ${result.job.error_code}` : ''}</p>}
    <button className="secondary-button" disabled={busy} onClick={reload}>재시도 상태 새로고침</button>
    <h4>원래 작업과 연결된 재시도 이력</h4>{history.error ? <p role="alert">{history.error}</p> : !history.data ? <p>재시도 이력을 불러오고 있습니다.</p> : <>{history.data.items.length === 0 ? <p>아직 재시도 이력이 없습니다.</p> : <ol>{history.data.items.map(row=><li key={row.request_id}><strong>{modeLabels[row.mode]} · {jobStatusLabels[row.job.status]}</strong><p><code>{row.job.id}</code> · {time.format(new Date(row.created_at))}</p>{row.note && <p>{row.note}</p>}<small>요청 관리자 {row.actor_id ?? '삭제된 계정'}{row.job.error_code ? ` · 실패 단계 ${row.job.error_code}` : ''}</small></li>)}</ol>}
      <div className="pagination"><button className="secondary-button" disabled={offset === 0} onClick={()=>{setHistory({});setOffset(n=>Math.max(0,n-20))}}>재시도 이력 이전</button><button className="secondary-button" disabled={offset+20 >= history.data.total || offset >= 10000} onClick={()=>{setHistory({});setOffset(n=>n+20)}}>재시도 이력 다음</button></div></>}
  </section>
}
