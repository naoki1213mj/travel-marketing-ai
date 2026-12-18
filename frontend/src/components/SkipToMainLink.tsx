import type { MouseEvent } from 'react'

export const MAIN_CONTENT_ID = 'main-content'

interface SkipToMainLinkProps {
  label: string
}

/** URL ハッシュ（承認ポータルの token を保持）を書き換えずにメイン領域へフォーカスを移すスキップリンク */
export function SkipToMainLink({ label }: SkipToMainLinkProps) {
  const handleClick = (event: MouseEvent<HTMLAnchorElement>) => {
    const target = document.getElementById(MAIN_CONTENT_ID)
    if (!target) return
    event.preventDefault()
    target.focus()
  }

  return (
    <a
      href={`#${MAIN_CONTENT_ID}`}
      onClick={handleClick}
      className="visually-hidden fixed left-4 top-3 z-50 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-semibold text-[var(--accent-ink)] shadow-lg"
    >
      {label}
    </a>
  )
}
