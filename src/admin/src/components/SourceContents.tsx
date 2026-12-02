import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError } from '../api'
import { createSourceApi, sourceStatuses } from '../sourceApi'
import type { SourceAction, SourceDetail, SourceEvent, SourceFilter, SourceItem, SourceKind, SourcePage, SourceStatus } from '../sourceApi'
import type { AdminConnection } from './AccessBoundary'
import StatusMessage from './StatusMessage'
const statusLabels: Record<SourceStatus,string> = { inherited: '원천 규칙 사용', review: '검수 대기', approved: '승인·게시 전', published: '게시 결정', rejected: '반려', hidden: '관리자 비공개' }
const actionLabels = { submit: '검수 시작', approve: '승인', reject: '반려', publish: '게시', unpublish: '비공개', source_refresh: '수집 내용 변경' }
const fieldLabels: Record<string,string> = { name: '이름', sido: '시도', sigungu: '시군구', address: '주소', latitude: '위도', longitude: '경도', eligibility_text: '이용 대상', hours_text: '운영 시간', contact_text: '문의처', source_url: '공식 출처', reference_date: '자료 기준일', quality_flags: '품질 확인 항목', month: '적용 월', terms: '재료 이름', image_url: '원천 이미지 주소', detail: '상세 안내', detail_status: '상세 수집 상태', linked_recipe_names: '연결된 레시피', official_related_recipes: '공식 연관 요리', shopping_search_url: '장보기 검색 주소' }
const time = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', dateStyle: 'medium', timeStyle: 'short' })
function message(e: unknown) { return e instanceof ApiError ? e.message : '자료 검수를 처리하지 못했습니다.' }
function display(v: unknown) { return v === null ? '확인되지 않음' : typeof v === 'string' ? v : JSON.stringify(v,null,2) }

export default function SourceContents({ connection, onDirtyChange }: { connection: AdminConnection; onDirtyChange: (v: boolean) => void }) {
  const api = useMemo(() => createSourceApi(connection.api,connection.session.token),[connection.api,connection.session.token])
  const [kind,setKind] = useState<SourceKind>('facility')
  const [status,setStatus] = useState('')
  const [query,setQuery] = useState('')
  const [filter,setFilter] = useState<SourceFilter>({ kind: 'facility',offset: 0 })
  const [selected,setSelected] = useState<SourceItem | null>(null)
  const [dirty,setDirty] = useState(false)
  const [refresh,setRefresh] = useState(0)
  const [result,setResult] = useState<{ data?: SourcePage<SourceItem>; error?: string; loading: boolean }>({ loading: true })
  const { session,invalidate } = connection
  useEffect(() => { onDirtyChange(dirty); return () => onDirtyChange(false) },[dirty,onDirtyChange])
  useEffect(() => { if (!dirty) return; const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }; window.addEventListener('beforeunload',warn); return () => window.removeEventListener('beforeunload',warn) },[dirty])
  useEffect(() => {
    const controller = new AbortController()
    api.list(filter,controller.signal).then(data => { if (!controller.signal.aborted) setResult({ data,loading: false }) }).catch((e: unknown) => { if (controller.signal.aborted) return; if (e instanceof ApiError && [401,403].includes(e.status)) { invalidate(session.token,e.message); return }; setResult({ error: message(e),loading: false }) })
    return () => controller.abort()
  },[api,filter,refresh,invalidate,session.token])
  function reload() { setResult({ loading: true }); setRefresh(n => n+1) }
  function select(row: SourceItem | null) { if (row?.kind === selected?.kind && row?.id === selected?.id) return; if (dirty && !window.confirm('저장하지 않은 검수 메모를 버리고 이동할까요?')) return; setDirty(false); setSelected(row) }
  function search(e: FormEvent) { e.preventDefault(); setResult({ loading: true }); setFilter({ kind,status: status ? status as SourceStatus : undefined,q: query.trim(),offset: 0 }) }
  return <div className="guide-workspace">
    <section className="card" aria-labelledby="source-list-title"><h3 id="source-list-title">시설·제철 원천 자료 검수</h3>
      <p>처음에는 기존 원천 공개 규칙을 유지합니다. 검수 시작 후에는 비공개가 되며, 승인과 게시를 각각 처리합니다. 관리자가 비공개한 자료는 재수집으로 다시 게시되지 않습니다.</p>
      <form className="collection-filters" onSubmit={search}><label>검수 자료 종류<select value={kind} onChange={e => setKind(e.target.value as SourceKind)}><option value="facility">급식 시설</option><option value="seasonal">제철 재료</option></select></label>
        <label>자료 검수 상태<select value={status} onChange={e => setStatus(e.target.value)}><option value="">전체</option>{sourceStatuses.map(s => <option key={s} value={s}>{statusLabels[s]}</option>)}</select></label>
        <label>자료 이름 검색<input value={query} maxLength={100} onChange={e => setQuery(e.target.value)} /></label><button className="retry-button" type="submit">검수 자료 조회</button><button className="secondary-button" type="button" onClick={reload}>자료 목록 새로고침</button>
      </form>
      {result.loading ? <StatusMessage status="loading" /> : result.error ? <StatusMessage status="error" message={result.error} onRetry={reload} /> : result.data && <><p role="status">조회 결과 {result.data.total}건</p>
        {!result.data.items.length ? <StatusMessage status="empty" message="조건에 맞는 검수 자료가 없습니다." /> : <ul className="guide-list">{result.data.items.map(row => <li key={row.id}><button className="guide-select" aria-pressed={selected?.id === row.id && selected.kind === row.kind} onClick={() => select(row)}><strong>{row.name}</strong><span>{statusLabels[row.status]} · {row.is_published ? '앱에 게시 중' : '앱 비공개'}{row.needs_review ? ' · 내용 변경 재검수 필요' : ''}</span><small>원천 확인일 {row.checked_on}</small></button></li>)}</ul>}
        <div className="pagination"><button className="secondary-button" disabled={filter.offset === 0} onClick={() => { setResult({ loading: true }); setFilter({ ...filter,offset: Math.max(0,filter.offset-20) }) }}>자료 이전 페이지</button><button className="secondary-button" disabled={filter.offset+20 >= result.data.total || filter.offset >= 10000} onClick={() => { setResult({ loading: true }); setFilter({ ...filter,offset: filter.offset+20 }) }}>자료 다음 페이지</button></div></>}
    </section>
    {selected && <SourceEditor key={`${selected.kind}:${selected.id}`} api={api} selected={selected} connection={connection} onDirty={setDirty} onSaved={reload} onClose={() => select(null)} />}
  </div>
}

function SourceEditor({ api,selected,connection,onDirty,onSaved,onClose }: { api: ReturnType<typeof createSourceApi>; selected: SourceItem; connection: AdminConnection; onDirty: (v:boolean) => void; onSaved: () => void; onClose: () => void }) {
  const [row,setRow] = useState<SourceDetail | null>(null)
  const [note,setNote] = useState('')
  const [loading,setLoading] = useState(true)
  const [busy,setBusy] = useState(false)
  const [blocked,setBlocked] = useState(false)
  const [error,setError] = useState('')
  const [notice,setNotice] = useState('')
  const [refresh,setRefresh] = useState(0)
  const [offset,setOffset] = useState(0)
  const [history,setHistory] = useState<{ data?: SourcePage<SourceEvent>; error?: string }>({})
  const mutation = useRef<AbortController | null>(null)
  const sending = useRef(false)
  const { session,invalidate } = connection
  useEffect(() => () => mutation.current?.abort(),[])
  useEffect(() => { onDirty(note.trim().length > 0); return () => onDirty(false) },[note,onDirty])
  useEffect(() => { const controller = new AbortController(); api.get(selected.kind,selected.id,controller.signal).then(data => { if (!controller.signal.aborted) { setRow(data); setLoading(false); setBlocked(false) } }).catch((e: unknown) => { if (controller.signal.aborted) return; if (e instanceof ApiError && [401,403].includes(e.status)) { invalidate(session.token,e.message); return }; setError(message(e)); setLoading(false) }); return () => controller.abort() },[api,selected.kind,selected.id,refresh,invalidate,session.token])
  useEffect(() => { if (!row) return; const controller = new AbortController(); api.audit(row,offset,controller.signal).then(data => { if (!controller.signal.aborted) setHistory({ data }) }).catch((e: unknown) => { if (controller.signal.aborted) return; if (e instanceof ApiError && [401,403].includes(e.status)) { invalidate(session.token,e.message); return }; setHistory({ error: message(e) }) }); return () => controller.abort() },[api,row,offset,invalidate,session.token])
  function reload() { setLoading(true); setRow(null); setBlocked(true); setError(''); setNotice('메모를 유지했습니다. 최신 자료와 검수 이력을 확인해 주세요.'); setHistory({}); setOffset(0); setRefresh(n => n+1) }
  async function perform(action: SourceAction) {
    if (!row || loading || blocked || sending.current) return
    if (['reject','unpublish'].includes(action) && !note.trim()) { setError('반려·비공개 사유를 적어 주세요.'); return }
    if (!window.confirm(`${actionLabels[action]} 처리할까요?${action === 'submit' ? ' 검수가 시작되면 앱에서 비공개됩니다.' : ''}`)) return
    sending.current = true; setBusy(true); setError(''); setNotice('')
    const controller = mutation.current = new AbortController()
    try { const saved = await api.action(row,action,note,controller.signal); if (controller.signal.aborted) return; setRow(saved); setNote(''); setHistory({}); setOffset(0); setNotice(`${actionLabels[action]} 처리했습니다.`); onSaved() }
    catch(e) { if (controller.signal.aborted) return; if (e instanceof ApiError && [401,403].includes(e.status)) { invalidate(session.token,e.message); return }; setBlocked(true); setError(`${message(e)} 처리 결과와 최신 자료를 다시 조회해 주세요. 자동 재전송하지 않습니다.`) }
    finally { if (!controller.signal.aborted) { sending.current = false; setBusy(false) } }
  }
  return <section className="card guide-editor" aria-labelledby="source-detail-title"><div className="guide-toolbar"><h3 id="source-detail-title">시설·제철 검수 상세</h3><button className="secondary-button" disabled={busy} onClick={onClose}>자료 검수 닫기</button></div>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}<button className="secondary-button" disabled={busy} onClick={reload}>최신 검수 자료 조회</button>
    {loading ? <StatusMessage status="loading" /> : row && <><h4>{row.name}</h4><p>{statusLabels[row.status]} · {row.is_published ? '앱에 게시 중' : '앱 비공개'}</p>
      {!row.source_eligible && <p className="notice">원천의 운영·상세 수집 조건을 충족하지 않아 승인·게시할 수 없습니다. 원천 자료를 확인해 주세요.</p>}{row.needs_review && <p role="alert">검수 후 내용이 변경됐습니다. 다시 검수를 시작해 주세요.</p>}
      <p>확인일 {row.checked_on} · 출처 {row.source_url}</p><dl>{Object.entries(row.content).map(([key,value]) => <div key={key}><dt>{fieldLabels[key] ?? key}</dt><dd><pre className="quality-value">{display(value)}</pre></dd></div>)}</dl>
      <label>자료 검수 메모<textarea value={note} maxLength={2000} disabled={busy} onChange={e => setNote(e.target.value)} placeholder="확인한 내용과 반려·비공개 사유. 개인정보는 적지 마세요." /></label>
      <div className="guide-actions">{row.actions.map(action => <button key={action} className={action === 'publish' ? 'retry-button' : 'secondary-button'} disabled={busy || blocked || (['reject','unpublish'].includes(action) && !note.trim())} onClick={() => void perform(action)}>{actionLabels[action]}</button>)}</div>
      <h4>자료 검수·게시 이력</h4>{history.error ? <p role="alert">{history.error}</p> : !history.data ? <StatusMessage status="loading" /> : <>{!history.data.items.length ? <p>아직 관리자 검수 이력이 없습니다.</p> : <ol>{history.data.items.map(entry => <li key={entry.id}><strong>{actionLabels[entry.action]} · {time.format(new Date(entry.created_at))}</strong>{entry.note && <p>{entry.note}</p>}<small>{entry.action === 'source_refresh' ? '수집 갱신' : `담당자 ${entry.actor_id ?? '삭제된 계정'}`} · 판본 {entry.version}</small></li>)}</ol>}<div className="pagination"><button className="secondary-button" disabled={offset === 0} onClick={() => { setHistory({}); setOffset(n => Math.max(0,n-20)) }}>검수 이력 이전</button><button className="secondary-button" disabled={offset+20 >= history.data.total || offset >= 10000} onClick={() => { setHistory({}); setOffset(n => n+20) }}>검수 이력 다음</button></div></>}
    </>}
  </section>
}
