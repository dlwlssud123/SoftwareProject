import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { createAdminApi } from '../src/api'
import { createRetryApi } from '../src/retryApi'
import type { RetryOptions } from '../src/retryApi'
import Collections from '../src/components/Collections'
import DataRetryPanel from '../src/components/DataRetryPanel'
import App from '../src/App'
const jobId = '00000000-0000-4000-8000-000000000001'
const childId = '00000000-0000-4000-8000-000000000002'
const requestId = '00000000-0000-4000-8000-000000000003'
const actor = '00000000-0000-4000-8000-000000000004'
const token = 'R'.repeat(43)
const root = '/api/v1/admin/data-jobs'
const original = { id:jobId,kind:'public_data_daily',status:'failed' as const,attempts:1,created_at:'2026-12-02T00:00:00Z',next_run_at:'2026-12-02T00:00:00Z',started_at:'2026-12-02T00:00:00Z',finished_at:'2026-12-02T00:01:00Z',error_code:'import_welfare' }
const options: RetryOptions = { enabled:true,worker_online:true,busy:false,modes:['welfare_only','full'],retryable_steps:['refresh','import_welfare','import_public_data'],steps_by_mode:{ welfare_only:['refresh','import_welfare'],full:['refresh','import_welfare','import_public_data'] },message:'재시도 작업자가 연결됐습니다.' }
const receipt = (nonce=requestId,status='queued') => ({ request_id:nonce,source_job_id:jobId,root_job_id:jobId,mode:'welfare_only',note:'운영 확인',actor_id:actor,created_at:'2026-12-02T00:03:00Z',job:{ ...original,id:childId,status,attempts:status==='queued'?0:1,error_code:null,started_at:null,finished_at:null } })
const page = (items:unknown[]) => ({ items,total:items.length,limit:20,offset:0 })
const reply = (data:unknown,status=200) => new Response(JSON.stringify({data,meta:{request_id:actor}}),{status})
function fixture() {
  let saved: ReturnType<typeof receipt> | null = null
  const send = vi.fn<typeof fetch>().mockImplementation(async (url,init)=>{
    const path = new URL(url.toString()).pathname
    if (path.endsWith('/retry-options')) return reply(options)
    if (path===root) return reply(page([original]))
    if (path.endsWith('/retries')) return reply(page(saved?[saved]:[]))
    if (init?.method==='POST') { const body=JSON.parse(init.body as string); saved={...receipt(body.request_id),mode:body.mode,note:body.note??null}; return reply(saved,201) }
    return saved?reply(saved):new Response('{}',{status:404})
  })
  const api=createAdminApi('https://example.test',send)
  const connection={api,session:{token,userId:actor,expiresAt:'2099-01-01T00:00:00Z'},invalidate:vi.fn(),logout:vi.fn()}
  const dirty=vi.fn()
  return {send,api,connection,dirty,panel:()=>render(<DataRetryPanel connection={connection} job={original} options={options} onDirty={dirty} onChanged={vi.fn()} onClose={vi.fn()}/>),setSaved:(value:ReturnType<typeof receipt>)=>{saved=value}}
}
async function openCollection() { const button=await screen.findByRole('button',{name:'재시도 검토'});await waitFor(()=>expect((button as HTMLButtonElement).disabled).toBe(false));fireEvent.click(button);await screen.findByLabelText('재수집 범위') }

it('adapter validates worker scope and public receipt, sends fixed-origin token and stable request id',async()=>{
  const f=fixture();const retry=createRetryApi(f.api,token)
  expect((await retry.options()).modes).toEqual(['welfare_only','full'])
  await retry.submit(jobId,{request_id:requestId,mode:'welfare_only',note:'확인'})
  expect(JSON.parse(f.send.mock.calls[1][1]!.body as string)).toEqual({request_id:requestId,mode:'welfare_only',note:'확인'})
  expect((f.send.mock.calls[1][1]?.headers as Headers).get('Authorization')).toBe(`Bearer ${token}`)
  await expect(retry.read('../../outside')).rejects.toThrow()
  f.send.mockResolvedValueOnce(reply({...receipt(),job:{...receipt().job,kind:'photo'}}))
  await expect(retry.read(requestId)).rejects.toThrow()
  f.send.mockResolvedValueOnce(reply({...options,modes:['shell']}))
  await expect(retry.options()).rejects.toThrow()
})

it('confirmation rejects cancellation and receipt is queued, not a completed collection',async()=>{
  const f=fixture();f.panel();await screen.findByText('아직 재시도 이력이 없습니다.')
  const confirm=vi.spyOn(window,'confirm').mockReturnValue(false)
  fireEvent.click(screen.getByRole('button',{name:'재수집 요청'}))
  expect(f.send.mock.calls.filter(c=>c[1]?.method==='POST')).toHaveLength(0)
  confirm.mockReturnValue(true)
  fireEvent.change(screen.getByLabelText('재시도 확인 메모'),{target:{value:'운영 확인'}})
  fireEvent.click(screen.getByRole('button',{name:'재수집 요청'}))
  const state=await screen.findByRole('status',{name:'재시도 처리 상태'})
  expect(state.textContent).toContain('대기')
  expect(state.textContent).not.toContain('성공')
  const posts=f.send.mock.calls.filter(c=>c[1]?.method==='POST')
  expect(posts).toHaveLength(1)
  const nonce=JSON.parse(posts[0][1]!.body as string).request_id
  f.setSaved(receipt(nonce,'running'))
  fireEvent.click(screen.getByRole('button',{name:'재시도 상태 새로고침'}))
  await waitFor(()=>expect(screen.getByRole('status',{name:'재시도 처리 상태'}).textContent).toContain('실행 중'))
})

it('lost response freezes payload and recovers the same accepted request without another POST',async()=>{
  const f=fixture();f.panel();await screen.findByText('아직 재시도 이력이 없습니다.')
  vi.spyOn(window,'confirm').mockReturnValue(true)
  fireEvent.change(screen.getByLabelText('재시도 확인 메모'),{target:{value:'보존할 확인 내용'}})
  f.send.mockImplementationOnce(async (_url,init)=>{const body=JSON.parse(init!.body as string);f.setSaved(receipt(body.request_id));throw new TypeError('connection lost')})
  fireEvent.click(screen.getByRole('button',{name:'재수집 요청'}))
  await screen.findByRole('alert')
  expect((screen.getByLabelText('재시도 확인 메모') as HTMLTextAreaElement).value).toBe('보존할 확인 내용')
  expect((screen.getByLabelText('재수집 범위') as HTMLSelectElement).disabled).toBe(true)
  expect((screen.getByRole('button',{name:'동일 요청 다시 전송'}) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button',{name:'전송 결과 확인'}))
  await screen.findByRole('status',{name:'재시도 처리 상태'})
  expect(f.send.mock.calls.filter(c=>c[1]?.method==='POST')).toHaveLength(1)
})

it('missing readback allows only the same nonce and payload to be retried',async()=>{
  const f=fixture();f.panel();await screen.findByText('아직 재시도 이력이 없습니다.')
  vi.spyOn(window,'confirm').mockReturnValue(true)
  f.send.mockRejectedValueOnce(new TypeError('connection lost'))
  fireEvent.click(screen.getByRole('button',{name:'재수집 요청'}))
  await screen.findByRole('alert')
  fireEvent.click(screen.getByRole('button',{name:'전송 결과 확인'}))
  await screen.findByText(/아직 이 요청이 확인되지 않습니다/)
  fireEvent.click(screen.getByRole('button',{name:'동일 요청 다시 전송'}))
  await screen.findByRole('status',{name:'재시도 처리 상태'})
  const bodies=f.send.mock.calls.filter(c=>c[1]?.method==='POST').map(c=>JSON.parse(c[1]!.body as string))
  expect(bodies).toHaveLength(2);expect(bodies[0]).toEqual(bodies[1])
})

it('worker refresh failure preserves memo and disables submission while close asks before discarding',async()=>{
  const f=fixture();render(<Collections connection={f.connection}/>);await openCollection()
  fireEvent.change(screen.getByLabelText('재시도 확인 메모'),{target:{value:'유지할 메모'}})
  f.send.mockImplementationOnce(async()=>reply(page([original]))).mockResolvedValueOnce(new Response('{}',{status:503}))
  fireEvent.click(screen.getByRole('button',{name:'새로고침'}))
  await screen.findByText(/서버에서 처리할 수 없습니다/)
  expect((screen.getByLabelText('재시도 확인 메모') as HTMLTextAreaElement).value).toBe('유지할 메모')
  expect((screen.getByRole('button',{name:'재수집 요청'}) as HTMLButtonElement).disabled).toBe(true)
  vi.spyOn(window,'confirm').mockReturnValue(false)
  fireEvent.click(screen.getByRole('button',{name:'재시도 닫기'}))
  expect(screen.getByLabelText('재시도 확인 메모')).toBeTruthy()
})

it('app navigation and logout retain unresolved retry draft',async()=>{
  const f=fixture();window.history.replaceState(null,'','/#collections');render(<App connection={f.connection}/>);await openCollection()
  fireEvent.change(screen.getByLabelText('재시도 확인 메모'),{target:{value:'미저장 확인 내용'}})
  vi.spyOn(window,'confirm').mockReturnValue(false)
  await act(async()=>{window.location.hash='overview';window.dispatchEvent(new HashChangeEvent('hashchange'))})
  expect(window.location.hash).toBe('#collections')
  fireEvent.click(screen.getByRole('button',{name:'로그아웃'}))
  expect(f.connection.logout).not.toHaveBeenCalled()
  expect(within(screen.getByRole('region',{name:'실패한 수집 재시도'})).getByLabelText('재시도 확인 메모')).toBeTruthy()
})
