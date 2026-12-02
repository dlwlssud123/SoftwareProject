import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { createAdminApi } from '../src/api'
import { createSourceApi } from '../src/sourceApi'
import type { SourceAction, SourceDetail } from '../src/sourceApi'
import SourceContents from '../src/components/SourceContents'
import App from '../src/App'

const key = '00000000-0000-4000-8000-000000000001'
const actor = '00000000-0000-4000-8000-000000000002'
const token = 'S'.repeat(43)
const root = '/api/v1/admin/source-contents'
const initial = (): SourceDetail => ({ kind: 'facility', id: key, name: '공공 급식소', source_url: 'https://example.org/official', checked_on: '2026-12-01', fingerprint: 'a'.repeat(64), version: 0, status: 'inherited', source_eligible: true, is_published: true, needs_review: false, content: { address: '대구광역시 남구', quality_flags: [], contact_text: '기관 문의처' }, actions: ['submit', 'unpublish'] })
const page = (items: unknown[]) => ({ items, total: items.length, limit: 20, offset: 0 })
const reply = (data: unknown, status = 200) => new Response(JSON.stringify({ data, meta: { request_id: actor } }), { status })
function next(row: SourceDetail, action: SourceAction): SourceDetail {
  const status = { submit: 'review', approve: 'approved', reject: 'rejected', publish: 'published', unpublish: 'hidden' } as const
  return { ...row, status: status[action], version: row.version+1, is_published: action === 'publish', actions: action === 'submit' ? ['approve','reject','unpublish'] : action === 'approve' ? ['publish','submit','unpublish'] : action === 'unpublish' ? ['submit'] : ['submit','unpublish'] }
}
function fixture(start = initial()) {
  let row = start
  const send = vi.fn<typeof fetch>().mockImplementation(async (url, options) => {
    const path = new URL(url.toString()).pathname
    if (options?.method === 'POST') { row = next(row,JSON.parse(options.body as string).action); return reply(row) }
    return reply(path === root ? page([row]) : path.endsWith('/audit') ? page([]) : row)
  })
  const api = createAdminApi('https://example.test',send)
  const connection = { api, session: { token, userId: actor, expiresAt: '2099-01-01T00:00:00Z' }, invalidate: vi.fn(), logout: vi.fn() }
  return { send, api, connection, show: () => render(<SourceContents connection={connection} onDirtyChange={vi.fn()} />) }
}
async function open() { fireEvent.click(await screen.findByRole('button',{ name: /공공 급식소/ })); await screen.findByLabelText('자료 검수 메모'); await screen.findByText('아직 관리자 검수 이력이 없습니다.') }

it('source API uses fixed origin, kind/status filters and snapshot/version CAS', async () => {
  const { api, send } = fixture(); const source = createSourceApi(api,token)
  await source.list({ kind: 'seasonal', status: 'review', q: ' 시금치 ', offset: 20 })
  expect(Object.fromEntries(new URL(send.mock.calls[0][0].toString()).searchParams)).toEqual({ kind: 'seasonal', status: 'review', q: '시금치', offset: '20', limit: '20' })
  expect((send.mock.calls[0][1]?.headers as Headers).get('Authorization')).toBe(`Bearer ${token}`)
  await source.action(initial(),'unpublish',' 출처 재확인 ')
  expect(JSON.parse(send.mock.calls[1][1]!.body as string)).toEqual({ action: 'unpublish', expected_version: 0, expected_fingerprint: 'a'.repeat(64), note: '출처 재확인' })
  await expect(source.get('facility','../../outside')).rejects.toThrow()
  send.mockResolvedValueOnce(reply({ ...initial(), actions: ['bypass'] }))
  await expect(source.get('facility',key)).rejects.toThrow()
  send.mockResolvedValueOnce(reply({ ...initial(), is_published: 'yes' }))
  await expect(source.get('facility',key)).rejects.toThrow()
})

it('review, approval and publication are separate confirmed actions', async () => {
  const f = fixture(); f.show(); await open()
  expect(screen.queryByRole('button',{ name: '게시' })).toBeNull()
  const confirm = vi.spyOn(window,'confirm').mockReturnValue(false)
  fireEvent.click(screen.getByRole('button',{ name: '검수 시작' }))
  expect(f.send.mock.calls.filter(c => c[1]?.method === 'POST')).toHaveLength(0)
  confirm.mockReturnValue(true)
  fireEvent.click(screen.getByRole('button',{ name: '검수 시작' }))
  await screen.findByText('검수 시작 처리했습니다.')
  fireEvent.click(screen.getByRole('button',{ name: '승인' }))
  await screen.findByText('승인 처리했습니다.')
  expect(within(screen.getByRole('region',{ name: '시설·제철 검수 상세' })).getByText('승인·게시 전 · 앱 비공개')).toBeTruthy()
  fireEvent.click(screen.getByRole('button',{ name: '게시' }))
  await screen.findByText('게시 처리했습니다.')
  expect(within(screen.getByRole('region',{ name: '시설·제철 검수 상세' })).getByText('게시 결정 · 앱에 게시 중')).toBeTruthy()
  expect(f.send.mock.calls.filter(c => c[1]?.method === 'POST').map(c => JSON.parse(c[1]!.body as string).action)).toEqual(['submit','approve','publish'])
})

it('unpublish requires reason and uncertain result preserves draft until explicit reload', async () => {
  const f = fixture(); f.show(); await open()
  vi.spyOn(window,'confirm').mockReturnValue(true)
  expect((screen.getByRole('button',{ name: '비공개' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('자료 검수 메모'),{ target: { value: '운영 시간 확인 필요' } })
  f.send.mockResolvedValueOnce(new Response(JSON.stringify({ error: { message: '수집 내용이 변경됐습니다.' } }),{ status: 409 }))
  fireEvent.click(screen.getByRole('button',{ name: '비공개' }))
  expect(await screen.findByRole('alert')).toHaveProperty('textContent',expect.stringContaining('자동 재전송하지 않습니다.'))
  expect((screen.getByLabelText('자료 검수 메모') as HTMLTextAreaElement).value).toBe('운영 시간 확인 필요')
  expect((screen.getByRole('button',{ name: '비공개' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button',{ name: '최신 검수 자료 조회' }))
  await screen.findByLabelText('자료 검수 메모')
  expect((screen.getByLabelText('자료 검수 메모') as HTMLTextAreaElement).value).toBe('운영 시간 확인 필요')
  expect((screen.getByRole('button',{ name: '비공개' }) as HTMLButtonElement).disabled).toBe(false)
})

it('closed sources cannot expose approval buttons and external image addresses remain text', async () => {
  const f = fixture({ ...initial(), source_eligible: false, is_published: false, content: { image_url: 'https://example.org/image.jpg' } })
  f.show(); await open()
  expect(screen.getByText(/원천의 운영·상세 수집 조건/)).toBeTruthy()
  expect(screen.queryByRole('button',{ name: '승인' })).toBeNull()
  expect(screen.queryByRole('button',{ name: '게시' })).toBeNull()
  expect(document.querySelector('img')).toBeNull()
  expect(f.send.mock.calls.every(c => new URL(c[0].toString()).origin === 'https://example.test')).toBe(true)
})

it('session failure invalidates access and dirty memo blocks menu and logout', async () => {
  const f = fixture(); window.history.replaceState(null,'','/#sources'); render(<App connection={f.connection} />); await open()
  fireEvent.change(screen.getByLabelText('자료 검수 메모'),{ target: { value: '유지할 메모' } })
  vi.spyOn(window,'confirm').mockReturnValue(false)
  await act(async () => { window.location.hash = 'overview'; window.dispatchEvent(new HashChangeEvent('hashchange')) })
  expect(window.location.hash).toBe('#sources')
  fireEvent.click(screen.getByRole('button',{ name: '로그아웃' }))
  expect(f.connection.logout).not.toHaveBeenCalled()
  f.send.mockResolvedValueOnce(new Response('{}',{ status: 403 }))
  fireEvent.click(screen.getByRole('button',{ name: '최신 검수 자료 조회' }))
  await waitFor(() => expect(f.connection.invalidate).toHaveBeenCalledWith(token,expect.any(String)))
})
