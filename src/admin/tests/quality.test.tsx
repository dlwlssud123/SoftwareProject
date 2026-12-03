import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { createAdminApi } from '../src/api'
import { createQualityApi } from '../src/qualityApi'
import type { QualityDetail } from '../src/qualityApi'
import QualityReviews from '../src/components/QualityReviews'
import App from '../src/App'

const key = '00000000-0000-4000-8000-000000000001'
const revision = '00000000-0000-4000-8000-000000000002'
const actor = '00000000-0000-4000-8000-000000000003'
const token = 'Q'.repeat(43)
const root = '/api/v1/admin/data-quality'
const initial = (): QualityDetail => ({ kind: 'recipe', id: key, revision_id: revision, title: '검토할 요리', provider: '공공 원천', source_id: 'R1', quality_status: 'hold', issues: [{ code: 'missing_step', field: 'MANUAL02' }], review: null, content: { steps: [{ source_no: 1, text: '끓인다.' }] } })
const page = (items: unknown[]) => ({ items, total: items.length, limit: 20, offset: 0 })
const reply = (data: unknown, status = 200) => new Response(JSON.stringify({ data, meta: { request_id: actor } }), { status })
function fixture() {
  let row = initial()
  const send = vi.fn<typeof fetch>().mockImplementation(async (url, options) => {
    const path = new URL(url.toString()).pathname
    if (options?.method === 'POST') {
      const body = JSON.parse(options.body as string)
      row = { ...row, review: { id: actor, version: (row.review?.version ?? 0)+1, status: body.status, note: body.note, actor_id: actor, created_at: '2026-12-02T03:00:00Z' } }
      return reply(row, 201)
    }
    return reply(path === root ? page([row]) : path.endsWith('/reviews') ? page(row.review ? [row.review] : []) : row)
  })
  const api = createAdminApi('https://example.test', send)
  const connection = { api, session: { token, userId: actor, expiresAt: '2099-01-01T00:00:00Z' }, invalidate: vi.fn(), logout: vi.fn() }
  return { send, api, connection, show: () => render(<QualityReviews connection={connection} onDirtyChange={vi.fn()} />) }
}
async function open() { fireEvent.click(await screen.findByRole('button', { name: /검토할 요리/ })); await screen.findByLabelText('검토 메모') }

it('adapter preserves filters, token and optimistic versions; rejects malformed replies and paths', async () => {
  const { api, send } = fixture(); const quality = createQualityApi(api, token)
  await quality.list({ kind: 'food', issues_only: false, review_status: 'pending', q: ' 100% ', offset: 20 })
  expect(Object.fromEntries(new URL(send.mock.calls[0][0].toString()).searchParams)).toEqual({ kind: 'food', issues_only: 'false', review_status: 'pending', q: '100%', offset: '20', limit: '20' })
  expect((send.mock.calls[0][1]?.headers as Headers).get('Authorization')).toBe(`Bearer ${token}`)
  await quality.save(initial(), 'needs_correction', ' 원천 재확인 ')
  expect(JSON.parse(send.mock.calls[1][1]!.body as string)).toEqual({ expected_revision_id: revision, expected_review_version: 0, status: 'needs_correction', note: '원천 재확인' })
  await quality.history(initial(), 20)
  expect(new URL(send.mock.calls[2][0].toString()).searchParams.get('revision_id')).toBe(revision)
  await expect(quality.get('recipe', '../../elsewhere')).rejects.toThrow()
  send.mockResolvedValueOnce(reply({ ...initial(), review: { status: 'approved' } }))
  await expect(quality.get('recipe', key)).rejects.toThrow()
})

it('requires memo and confirmation, saves without changing source hold or publishing', async () => {
  const f = fixture(); f.show(); await open()
  expect(screen.getByText(/MANUAL02/)).toBeTruthy()
  expect(screen.getByText(/끓인다/)).toBeTruthy()
  expect((screen.getByRole('button', { name: '검토 기록 저장' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('검토 메모'), { target: { value: '누락 원천 확인 필요' } })
  fireEvent.change(screen.getByLabelText('검토 결과'), { target: { value: 'needs_correction' } })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  fireEvent.click(screen.getByRole('button', { name: '검토 기록 저장' }))
  expect(f.send.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(0)
  confirm.mockReturnValue(true)
  fireEvent.click(screen.getByRole('button', { name: '검토 기록 저장' }))
  await screen.findByText('검토 결과를 기록했습니다.')
  expect(f.send.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1)
  expect((screen.getByLabelText('검토 메모') as HTMLTextAreaElement).value).toBe('')
  expect(screen.getByText(/원천 번호 R1 · 판정 hold/)).toBeTruthy()
  expect(await screen.findByText(/검토자/)).toBeTruthy()
})

it('uncertain save keeps memo and blocks retries until explicit reload', async () => {
  const f = fixture(); f.show(); await open(); await screen.findByText('아직 검토 기록이 없습니다.')
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  fireEvent.change(screen.getByLabelText('검토 메모'), { target: { value: '유지할 메모' } })
  f.send.mockResolvedValueOnce(new Response(JSON.stringify({ error: { message: '자료가 바뀌었습니다.' } }), { status: 409 }))
  fireEvent.click(screen.getByRole('button', { name: '검토 기록 저장' }))
  expect(await screen.findByRole('alert')).toHaveProperty('textContent', expect.stringContaining('자동으로 재전송하지 않습니다.'))
  expect((screen.getByLabelText('검토 메모') as HTMLTextAreaElement).value).toBe('유지할 메모')
  expect((screen.getByRole('button', { name: '검토 기록 저장' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: '최신 자료 다시 조회' }))
  await screen.findByLabelText('검토 메모')
  expect((screen.getByLabelText('검토 메모') as HTMLTextAreaElement).value).toBe('유지할 메모')
  expect((screen.getByRole('button', { name: '검토 기록 저장' }) as HTMLButtonElement).disabled).toBe(false)
})

it('expired administrator invalidates access rather than showing empty data', async () => {
  const f = fixture(); f.send.mockResolvedValueOnce(new Response('{}', { status: 403 })); f.show()
  await waitFor(() => expect(f.connection.invalidate).toHaveBeenCalledWith(token, expect.any(String)))
  expect(screen.queryByText('조건에 맞는 품질 검토 자료가 없습니다.')).toBeNull()
})

it('failed refresh hides old detail and preserves draft for a later successful read', async () => {
  const f = fixture(); f.show(); await open(); await screen.findByText('아직 검토 기록이 없습니다.')
  fireEvent.change(screen.getByLabelText('검토 메모'), { target: { value: '보존할 초안' } })
  f.send.mockResolvedValueOnce(new Response('{}', { status: 503 }))
  fireEvent.click(screen.getByRole('button', { name: '최신 자료 다시 조회' }))
  await screen.findByRole('alert')
  expect(screen.queryByRole('button', { name: '검토 기록 저장' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '최신 자료 다시 조회' }))
  await screen.findByLabelText('검토 메모')
  expect((screen.getByLabelText('검토 메모') as HTMLTextAreaElement).value).toBe('보존할 초안')
})

it('navigation and logout protect dirty review memo', async () => {
  const f = fixture(); window.history.replaceState(null, '', '/#quality'); render(<App connection={f.connection} />); await open()
  fireEvent.change(screen.getByLabelText('검토 메모'), { target: { value: '유지할 메모' } })
  vi.spyOn(window, 'confirm').mockReturnValue(false)
  await act(async () => { window.location.hash = 'overview'; window.dispatchEvent(new HashChangeEvent('hashchange')) })
  expect(window.location.hash).toBe('#quality')
  expect((screen.getByLabelText('검토 메모') as HTMLTextAreaElement).value).toBe('유지할 메모')
  fireEvent.click(screen.getByRole('button', { name: '로그아웃' }))
  expect(f.connection.logout).not.toHaveBeenCalled()
})
