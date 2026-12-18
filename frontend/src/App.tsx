import { useState } from 'react'
import { ManagerApprovalShell } from './components/ManagerApprovalShell'
import { TravelShowcaseShell } from './components/TravelShowcaseShell'
import { WorkbenchShell } from './components/WorkbenchShell'
import { readAppMode, readInitialWorkbenchDomain, readManagerPortalRequest } from './lib/app-route'

/**
 * 製品面を URL で 1 つだけ選んでマウントするルーター。
 * 既定 / は日常の審査ワークベンチ、?mode=showcase は旅行 4IQ ショーケース単独、承認リンクは上長承認ポータル。
 * 選ばなかった製品面の hooks（ショーケースの SSE 接続や保留中の Work IQ 要求の自動再開）は一切動かさない。
 */
function App() {
  const [route] = useState(() => {
    const { search, hash } = window.location
    return {
      managerPortalRequest: readManagerPortalRequest(search, hash),
      appMode: readAppMode(search),
      initialWorkbenchDomain: readInitialWorkbenchDomain(search),
    }
  })

  if (route.managerPortalRequest) return <ManagerApprovalShell request={route.managerPortalRequest} />
  if (route.appMode === 'pipeline') return <TravelShowcaseShell />
  return <WorkbenchShell initialDomainId={route.initialWorkbenchDomain} />
}

export default App
