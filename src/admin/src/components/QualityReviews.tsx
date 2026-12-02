import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError } from '../api'
import { createQualityApi, qualityKinds } from '../qualityApi'
import type { QualityDetail, QualityFilter, QualityItem, QualityKind, QualityPage, QualityReview, ReviewState } from '../qualityApi'
import type { AdminConnection } from './AccessBoundary'
import StatusMessage from './StatusMessage'

const kinds = { recipe: '레시피', food: '식품 영양', welfare: '복지' }
const states = { pending: '미검토', reviewed: '검토 완료', needs_correction: '수정 필요' }
const time = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', dateStyle: 'medium', timeStyle: 'short' })
const errorMessage = (e: unknown) => e instanceof ApiError ? e.message : '품질 검토를 처리하지 못했습니다.'
const contentLabels: Record<string, string> = { corrections: '원천 보정 내역', steps: '조리 순서', ingredients: '재료와 분량', source_nutrition: '원천 영양 값', application: '신청 방법', contacts: '문의처', method: '조리법', category: '분류', nutrition_basis: '영양 기준', source_weight_text: '원천 중량', missing_step_nos: '누락된 조리 순서', basis_text: '영양 기준량', basis_unit: '기준 단위', nutrients: '영양 원천 값', summary: '요약', target_text: '지원 대상', selection_text: '선정 기준', benefit_text: '지원 내용', source_url: '공식 출처', detail_state: '상세 수집 상태', publication_status: '원천 공개 상태' }
function valueText(value: unknown): string { return value === null ? '확인되지 않음' : typeof value === 'string' ? value : JSON.stringify(value, null, 2) }

export default function QualityReviews({ connection, onDirtyChange }: { connection: AdminConnection; onDirtyChange: (v: boolean) => void }) {
  const api = useMemo(() => createQualityApi(connection.api, connection.session.token), [connection.api, connection.session.token])
  const [filter, setFilter] = useState<QualityFilter>({ kind: 'recipe', issues_only: true, offset: 0 })
  const [kind, setKind] = useState<QualityKind>('recipe')
  const [query, setQuery] = useState('')
  const [state, setState] = useState('')
  const [issuesOnly, setIssuesOnly] = useState(true)
  const [selection, setSelection] = useState<QualityItem | null>(null)
  const [dirty, setDirty] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [result, setResult] = useState<{ data?: QualityPage<QualityItem>; error?: string; loading: boolean }>({ loading: true })
  const { invalidate, session } = connection
  useEffect(() => { onDirtyChange(dirty); return () => onDirtyChange(false) }, [dirty, onDirtyChange])
  useEffect(() => { if (!dirty) return; const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }; window.addEventListener('beforeunload', warn); return () => window.removeEventListener('beforeunload', warn) }, [dirty])
  useEffect(() => {
    const controller = new AbortController()
    api.list(filter, controller.signal).then(data => { if (!controller.signal.aborted) setResult({ data, loading: false }) }).catch((e: unknown) => {
      if (controller.signal.aborted) return
      if (e instanceof ApiError && [401, 403].includes(e.status)) { invalidate(session.token, e.message); return }
      setResult({ error: errorMessage(e), loading: false })
    })
    return () => controller.abort()
  }, [api, filter, refresh, invalidate, session.token])
  function reload() { setResult({ loading: true }); setRefresh(n => n + 1) }
  function select(row: QualityItem | null) {
    if (row?.kind === selection?.kind && row?.id === selection?.id) return
    if (dirty && !window.confirm('저장하지 않은 검토 메모를 버리고 이동할까요?')) return
    setDirty(false); setSelection(row)
  }
  function search(e: FormEvent) { e.preventDefault(); setResult({ loading: true }); setFilter({ kind, q: query.trim(), review_status: state ? state as ReviewState : undefined, issues_only: issuesOnly, offset: 0 }) }
  return <div className="guide-workspace">
    <section className="card" aria-labelledby="quality-list-title">
      <h3 id="quality-list-title">원천 데이터 품질 검토</h3>
      <p>현재 판본의 수집 판정과 문제 항목을 확인합니다. 검토 완료는 원천 수정이나 게시 승인이 아니며, 기존 보류·공개 제한을 바꾸지 않습니다.</p>
      <form className="collection-filters" onSubmit={search}>
        <label>자료 종류<select value={kind} onChange={e => setKind(e.target.value as QualityKind)}>{qualityKinds.map(k => <option key={k} value={k}>{kinds[k]}</option>)}</select></label>
        <label>검토 상태<select value={state} onChange={e => setState(e.target.value)}><option value="">전체</option>{Object.entries(states).map(([k,v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label>자료 이름 검색<input value={query} maxLength={100} onChange={e => setQuery(e.target.value)} /></label>
        <label><input type="checkbox" checked={issuesOnly} onChange={e => setIssuesOnly(e.target.checked)} />문제 항목만</label>
        <button className="retry-button" type="submit">품질 조회</button><button className="secondary-button" type="button" onClick={reload}>목록 새로고침</button>
      </form>
      {result.loading ? <StatusMessage status="loading" /> : result.error ? <StatusMessage status="error" message={result.error} onRetry={reload} /> : result.data && <>
        <p role="status">{kinds[filter.kind]} {result.data.total}건</p>
        {!result.data.items.length ? <StatusMessage status="empty" message="조건에 맞는 품질 검토 자료가 없습니다." /> : <ul className="guide-list">{result.data.items.map(row => <li key={row.id}><button className="guide-select" aria-pressed={selection?.id === row.id && selection.kind === row.kind} onClick={() => select(row)}><strong>{row.title}</strong><span>원천 판정 {row.quality_status} · {states[row.review?.status ?? 'pending']}</span><small>{row.provider} · 문제 {row.issues.length}개</small></button></li>)}</ul>}
        <div className="pagination"><button className="secondary-button" disabled={filter.offset === 0} onClick={() => { setResult({ loading: true }); setFilter({ ...filter, offset: Math.max(0, filter.offset - 20) }) }}>품질 이전 페이지</button><button className="secondary-button" disabled={filter.offset + 20 >= result.data.total || filter.offset >= 10000} onClick={() => { setResult({ loading: true }); setFilter({ ...filter, offset: filter.offset + 20 }) }}>품질 다음 페이지</button></div>
      </>}
    </section>
    {selection && <QualityEditor key={`${selection.kind}:${selection.id}`} api={api} selection={selection} connection={connection} onDirty={setDirty} onSaved={reload} onClose={() => select(null)} />}
  </div>
}

function QualityEditor({ api, selection, connection, onDirty, onSaved, onClose }: { api: ReturnType<typeof createQualityApi>; selection: QualityItem; connection: AdminConnection; onDirty: (v: boolean) => void; onSaved: () => void; onClose: () => void }) {
  const [row, setRow] = useState<QualityDetail | null>(null)
  const [note, setNote] = useState('')
  const [status, setStatus] = useState<QualityReview['status']>('reviewed')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [loading, setLoading] = useState(true)
  const [blocked, setBlocked] = useState(false)
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [historyOffset, setHistoryOffset] = useState(0)
  const [history, setHistory] = useState<{ data?: QualityPage<QualityReview>; error?: string }>({})
  const mutation = useRef<AbortController | null>(null)
  const sending = useRef(false)
  const { session, invalidate } = connection
  useEffect(() => () => mutation.current?.abort(), [])
  useEffect(() => { onDirty(note.trim().length > 0); return () => onDirty(false) }, [note, onDirty])
  useEffect(() => {
    const controller = new AbortController()
    api.get(selection.kind, selection.id, controller.signal).then(data => { if (!controller.signal.aborted) { setRow(data); setLoading(false); setBlocked(false) } }).catch((e: unknown) => {
      if (controller.signal.aborted) return
      if (e instanceof ApiError && [401, 403].includes(e.status)) { invalidate(session.token, e.message); return }
      setLoading(false); setError(errorMessage(e))
    })
    return () => controller.abort()
  }, [api, selection.kind, selection.id, refresh, invalidate, session.token])
  useEffect(() => {
    if (!row) return
    const controller = new AbortController()
    api.history(row, historyOffset, controller.signal).then(data => { if (!controller.signal.aborted) setHistory({ data }) }).catch((e: unknown) => {
      if (controller.signal.aborted) return
      if (e instanceof ApiError && [401,403].includes(e.status)) { invalidate(session.token, e.message); return }
      setHistory({ error: errorMessage(e) })
    })
    return () => controller.abort()
  }, [api, row, historyOffset, invalidate, session.token])
  async function save(e: FormEvent) {
    e.preventDefault()
    if (!row || sending.current || blocked || loading || !note.trim()) return
    if (!window.confirm(`${states[status]}로 기록할까요? 원천 데이터와 공개 상태는 바뀌지 않습니다.`)) return
    sending.current = true; setBusy(true); setError(''); setNotice('')
    const controller = mutation.current = new AbortController()
    try {
      const saved = await api.save(row, status, note, controller.signal)
      if (controller.signal.aborted) return
      setRow(saved); setNote(''); setHistoryOffset(0); setHistory({}); setNotice('검토 결과를 기록했습니다.'); onSaved()
    } catch (e) {
      if (controller.signal.aborted) return
      if (e instanceof ApiError && [401,403].includes(e.status)) { invalidate(session.token, e.message); return }
      setBlocked(true); setError(`${errorMessage(e)} 저장 여부와 최신 판본을 다시 조회한 뒤 메모를 확인해 주세요. 자동으로 재전송하지 않습니다.`)
    } finally { if (!controller.signal.aborted) { sending.current = false; setBusy(false) } }
  }
  function reload() { setLoading(true); setRow(null); setBlocked(true); setError(''); setNotice('입력한 메모는 유지했습니다. 최신 판본과 비교한 뒤 저장해 주세요.'); setHistory({}); setHistoryOffset(0); setRefresh(n => n+1) }
  return <section className="card" aria-labelledby="quality-detail-title">
    <div className="guide-toolbar"><h3 id="quality-detail-title">품질 검토 상세</h3><button className="secondary-button" disabled={busy} onClick={onClose}>검토 닫기</button></div>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    <button className="secondary-button" disabled={busy} onClick={reload}>최신 자료 다시 조회</button>
    {loading ? <StatusMessage status="loading" /> : row && <>
      <h4>{row.title}</h4><p>원천 {row.provider} · 원천 번호 {row.source_id} · 판정 {row.quality_status}</p>
      <p>현재 검토: {states[row.review?.status ?? 'pending']}{row.review ? ` · ${time.format(new Date(row.review.created_at))} · ${row.review.note}` : ''}</p>
      <h4>문제 항목</h4>{row.issues.length ? <ul>{row.issues.map((issue,i) => <li key={i}><pre className="quality-value">{valueText(issue)}</pre></li>)}</ul> : <p>기록된 문제 항목이 없습니다.</p>}
      <h4>현재 수집 내용</h4><dl>{Object.entries(row.content).map(([key,value]) => <div key={key}><dt>{contentLabels[key] ?? key}</dt><dd><pre className="quality-value">{valueText(value)}</pre></dd></div>)}</dl>
      <form className="guide-form" onSubmit={save}>
        <label>검토 결과<select value={status} disabled={busy} onChange={e => setStatus(e.target.value as QualityReview['status'])}><option value="reviewed">검토 완료</option><option value="needs_correction">수정 필요</option></select></label>
        <label>검토 메모<textarea value={note} maxLength={2000} disabled={busy} onChange={e => setNote(e.target.value)} placeholder="확인한 문제와 후속 조치를 적어 주세요. 개인정보는 적지 마세요." /></label>
        <button className="retry-button" type="submit" disabled={busy || blocked || !note.trim()}>{busy ? '검토 저장 중…' : '검토 기록 저장'}</button>
      </form>
      <h4>현재 판본의 검토 이력</h4>{history.error ? <p role="alert">{history.error}</p> : !history.data ? <StatusMessage status="loading" /> : <>
        {!history.data.items.length ? <p>아직 검토 기록이 없습니다.</p> : <ol>{history.data.items.map(entry => <li key={entry.id}><strong>{states[entry.status]} · {time.format(new Date(entry.created_at))}</strong><p>{entry.note}</p><small>검토자 {entry.actor_id ?? '삭제된 계정'} · 기록 {entry.version}</small></li>)}</ol>}
        <div className="pagination"><button className="secondary-button" disabled={historyOffset === 0} onClick={() => { setHistory({}); setHistoryOffset(n => Math.max(0,n-20)) }}>이력 이전</button><button className="secondary-button" disabled={historyOffset+20 >= history.data.total || historyOffset >= 10000} onClick={() => { setHistory({}); setHistoryOffset(n => n+20) }}>이력 다음</button></div>
      </>}
    </>}
  </section>
}
