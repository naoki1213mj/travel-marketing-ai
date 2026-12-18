interface WorkbenchUnifiedDiffProps {
  diff: string
}

/** unified diff（--- / +++ / @@ / + / -）を行単位で色分けして表示する。HTML として解釈せずテキストのまま描画する */
export function WorkbenchUnifiedDiff({ diff }: WorkbenchUnifiedDiffProps) {
  return (
    <pre className="whitespace-pre-wrap break-words rounded-2xl border border-[var(--panel-border)] bg-[var(--panel-strong)] p-4 font-mono text-xs leading-relaxed">
      {diff.split('\n').map((line, i) => {
        const colorClass =
          line.startsWith('+') && !line.startsWith('+++')
            ? 'bg-emerald-500/12 text-emerald-800 dark:text-emerald-300'
            : line.startsWith('-') && !line.startsWith('---')
              ? 'bg-rose-500/12 text-rose-800 dark:text-rose-300'
              : line.startsWith('@@')
                ? 'text-[var(--accent-strong)] font-semibold'
                : 'text-[var(--text-secondary)]'
        return (
          <div key={i} className={`px-2 py-0.5 ${colorClass}`}>
            {line || ' '}
          </div>
        )
      })}
    </pre>
  )
}
