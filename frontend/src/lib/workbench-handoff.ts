/** 制作パイプラインから正式審査ワークベンチへ引き渡す原稿ペイロード。 */
export interface PendingHandoffDocument {
  /** 再送・重複消費を防ぐ単調増加 ID */
  id: number
  /** 審査案件の初期タイトル */
  title: string
  /** 引き渡す原稿本文（Markdown / プレーンテキスト） */
  document: string
  /** 初期選択する Domain Pack ID（既定: travel） */
  domainId?: string
  /** 画面上の引き継ぎ元ラベル（例: 企画書制作テンプレートより引き継ぎ） */
  sourceLabel?: string
}
