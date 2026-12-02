import { useEffect, useState } from 'react'
import './App.css'
import Collections from './components/Collections'
import UsageDashboard from './components/UsageDashboard'
import Guides from './components/Guides'
import TopicRequests from './components/TopicRequests'
import CommunityReports from './components/CommunityReports'
import QualityReviews from './components/QualityReviews'
import SourceContents from './components/SourceContents'
import type { AdminConnection } from './components/AccessBoundary'

const pages = {
  usage: { title: '앱 이용 현황', description: '기능별 요청·오류·응답 시간과 사용 편의 기록을 확인합니다.' },
  community: {
    title: '커뮤니티 신고',
    description: '문제가 있는 글의 신고를 확인하고 숨김·기각을 처리합니다.',
  },
  overview: {
    title: '관리자 홈',
    description: '수집·콘텐츠·품질 검토 현황을 확인하는 공간입니다.',
  },
  collections: {
    title: '수집 상태',
    description: '실제 수집 작업·처리 결과·실패 단계를 확인합니다.',
  },
  contents: {
    title: '콘텐츠 검수',
    description: '생활 가이드를 작성하고 출처 확인·검수·게시를 진행합니다.',
  },
  sources: { title: '시설·제철 검수', description: '급식 시설·제철 자료를 검수하고 게시·비공개를 관리합니다.' },
  quality: {
    title: '품질 검토',
    description: '누락·중복·형식 오류 등 데이터 품질을 검토합니다.',
  },
  requests: {
    title: '주제 요청',
    description: '앱의 생활 안내·영상 요청을 검토하고 답변·게시 안내를 연결합니다.',
  },
}

type PageKey = keyof typeof pages

function readPage(): PageKey {
  const key = window.location.hash.slice(1)
  return Object.hasOwn(pages, key) ? (key as PageKey) : 'overview'
}

export default function App({ connection }: { connection: AdminConnection }) {
  const [page, setPage] = useState<PageKey>(readPage)
  const [leaving, setLeaving] = useState(false)
  const [guideDirty, setGuideDirty] = useState(false)
  const [topicDirty, setTopicDirty] = useState(false)
  const [communityDirty, setCommunityDirty] = useState(false)
  const [qualityDirty, setQualityDirty] = useState(false)
  const [sourceDirty, setSourceDirty] = useState(false)
  const [collectionDirty, setCollectionDirty] = useState(false)

  useEffect(() => {
    const update = () => {
      const target = readPage()
      if (target === page) return
      if (collectionDirty && !window.confirm('메모·미확인 재시도 요청을 두고 이동할까요?')) {
        window.history.replaceState(null, '', `#${page}`)
        return
      }
      if (sourceDirty && !window.confirm('저장하지 않은 자료 검수 메모를 버리고 이동할까요?')) {
        window.history.replaceState(null, '', `#${page}`)
        return
      }
      if (qualityDirty && !window.confirm('저장하지 않은 검토 메모를 버리고 이동할까요?')) {
        window.history.replaceState(null, '', `#${page}`)
        return
      }
      if (communityDirty && !window.confirm('저장하지 않은 신고 처리 내용을 버리고 이동할까요?')) {
        window.history.replaceState(null, '', `#${page}`)
        return
      }
      if (guideDirty && !window.confirm('저장하지 않은 가이드 변경을 버리고 이동할까요?')) {
        window.history.replaceState(null, '', `#${page}`)
        return
      }
      if (topicDirty && !window.confirm('저장하지 않은 답변을 버리고 이동할까요?')) {
        window.history.replaceState(null, '', `#${page}`)
        return
      }
      setPage(target)
    }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [page, guideDirty, topicDirty, communityDirty, qualityDirty, sourceDirty, collectionDirty])

  useEffect(() => {
    document.title = `${pages[page].title} | ValueFlow`
  }, [page])

  return (
    <div className="admin-layout">
      <aside className="sidebar">
        <h1>ValueFlow</h1>
        <p>관리자 웹</p>

        <nav aria-label="관리자 메뉴">
          {Object.entries(pages).map(([key, value]) => (
            <a
              key={key}
              href={`#${key}`}
              aria-current={page === key ? 'page' : undefined}
            >
              {value.title}
            </a>
          ))}
        </nav>
      </aside>

      <main className="main-content">
        <header className="page-header">
          <div>
            <span className="eyebrow">VALUEFLOW ADMIN</span>
            <h2>{pages[page].title}</h2>
          </div>
          <button className="secondary-button" disabled={leaving} onClick={async () => {
            if (collectionDirty && !window.confirm('메모·미확인 재시도 요청을 두고 로그아웃할까요?')) return
            if (sourceDirty && !window.confirm('저장하지 않은 자료 검수 메모를 버리고 로그아웃할까요?')) return
            if (qualityDirty && !window.confirm('저장하지 않은 검토 메모를 버리고 로그아웃할까요?')) return
            if (communityDirty && !window.confirm('저장하지 않은 신고 처리 내용을 버리고 로그아웃할까요?')) return
            if (guideDirty && !window.confirm('저장하지 않은 가이드 변경을 버리고 로그아웃할까요?')) return
            if (topicDirty && !window.confirm('저장하지 않은 답변을 버리고 로그아웃할까요?')) return
            setLeaving(true)
            try { await connection.logout() } finally { setLeaving(false) }
          }}>{leaving ? '로그아웃 중…' : '로그아웃'}</button>
        </header>

        <p className="notice">
          서버에서 확인한 관리자 세션으로 접속했습니다. 수집 현황은 실제 API를 사용합니다.
          생활 가이드 검수·게시, 주제 요청 답변과 원천 데이터 품질 검토를 서버에 기록합니다.
        </p>

        {page === 'overview' ? (
          <div className="card-grid">
            {Object.entries(pages)
              .filter(([key]) => key !== 'overview')
              .map(([key, value]) => (
                <a className="card menu-card" href={`#${key}`} key={key}>
                  <h3>{value.title}</h3>
                  <p>{value.description}</p>
                  <span>화면 열기 →</span>
                </a>
              ))}
          </div>
        ) : page === 'sources' ? <SourceContents key={connection.session.token} connection={connection} onDirtyChange={setSourceDirty} /> : page === 'usage' ? <UsageDashboard key={connection.session.token} connection={connection} /> : page === 'community' ? <CommunityReports key={connection.session.token} connection={connection} onDirtyChange={setCommunityDirty} /> : page === 'collections' ? <Collections key={connection.session.token} connection={connection} onDirtyChange={setCollectionDirty} /> : page === 'contents' ? <Guides connection={connection} onDirtyChange={setGuideDirty} /> : page === 'requests' ? <TopicRequests key={connection.session.userId} connection={connection} onDirtyChange={setTopicDirty} /> : (
          <QualityReviews key={connection.session.token} connection={connection} onDirtyChange={setQualityDirty} />
        )}
      </main>
    </div>
  )
}
