# 根拠付き文書審査ワークベンチ 第一原理リデザイン設計書（Phase 7・案 A）

- **作成日**: 2026-12-18
- **ステータス**: Builder Check 反映済・設計承認待ち
- **対象リポジトリ**: `travel-marketing-ai`
- **選択アプローチ**: **案 A — 審査プロダクト本気化**（分離・引き算 → 二層審査［決定的＋全文 LLM］ → 構造化正本突合 → 2人承認回付 → 重点業界深掘り）

---

## 1. 目的と背景（第一原理からの問い直し）

### 1.1 解くべき本当の問題
日本の企業・自治体における「対外文書（広告・販売図面・約款・規約・見積提案書等）の事前審査」で実際に膨大な人時とリードタイムを消費している物理的・組織的ボトルネックは次の 4 点である。

1. **正本との突合コスト**: 原稿と正本（物件台帳・価格表・商品マスター・法定免許情報）の数値・条件・日付を目視で突き合わせる作業。
2. **言い換え・文脈違反の見落とし**: 単純な NG ワードはベテランなら数秒で見つけるが、言い換え表現・注記（ヘッダー/フッター/脚注）の不整合・根拠なき優位表現は熟練者でも取りこぼす。
3. **作成者 ↔ 審査者/法務の差し戻し往復（待ち時間）**: 「作成者が修正 → 審査者が再確認 → どこを直したか分からない → 再差し戻し」の往復と版取り違え。
4. **原本書式を壊さず修正版・監査証跡を残す手間**: Word 変更履歴や根拠対応表の作成、承認済み版と提出版の同一性証明。

### 1.2 現行実装の根本的欠陥（3 モデル客観査定の統合）
現行実装には、エンタープライズ品質のコア資産（OOXML レベルの局所パッチ・Word 変更履歴生成・決定的計算チェッカー・カバレッジ開示・ETag/CAS 永続化）が既に存在する。一方で、ハッカソンおよび Microsoft 4IQ ショーケース由来の前提が足を引っ張り、顧客目線で以下の 5 つの致命的ギャップが生じている。

| # | 現行の欠陥 | 顧客商談・実務で起きる破綻 |
|---|---|---|
| 1 | **7 業界ぜんぶ薄く（計 34 ルール・AI 補助既定 OFF・先頭 200 行/6,000 字上限）** | 顧客が自社の実資料をドロップした瞬間に言い換え表現を大量スルーし「正規表現の玩具」と見抜かれる |
| 2 | **正本突合が「価格の近さ」推測のみで ID/SKU 同定がない** | 別商品の価格が誤混入するリスクがあり、最も価値の高い「台帳突合」が実務に耐えない |
| 3 | **審査ワークベンチが `owner_id` による 1 人完結（自己承認）** | 「差し戻し往復の削減」「職務分掌・監査」という主力価値提案を実物で証明できない（旅行側にある上司承認ポータル資産が審査側に未接続） |
| 4 | **製品像の三分裂と飾りテレメトリ** | 日常画面に「企画書をつくる（旅行サンプル）」タブと「商談・管理」ボタンが居座り、判定に未使用（`used_in_verdict=False`）の Foundry IQ 照会や MS 社内用 `proposal_review` Pack が露出している |
| 5 | **サンプルがテキスト固定＆PoC 評価がルール ID 集合一致のみ** | 初回デモで最大の差別化である「Word 原本書式維持＋変更履歴」を実演できず、PoC 評価も位置別再現率・実ファイル赤入れを取り込めない |

---

## 2. ゴール / 非ゴール / アンチゴール

### ゴール（成功の定義）
1. **初見 10 秒で製品像が一本化する**: 顧客が開く既定 URL `/` が純粋な「根拠付き文書審査ワークベンチ」になり、旅行デモ・営業ツール・ベンダー用語が一切混入しない。
2. **顧客の実資料を投入しても崩れない二層審査**: Layer 1（決定的ルール＋計算＋構造化正本突合＋Word ヘッダー/フッター/脚注抽出）と Layer 2（全文チャンク LLM 意味・言い換え審査、既定 ON）が連動し、「確定指摘」と「AI 確認候補」を誠実に分離する。
3. **1 クリックで正本根拠付きの修正から 2 人承認回付まで完走する**: 物件台帳 / 価格表 `.xlsx`・`.csv` のセル座標を引用して修正し、作成者 → 審査者/承認者（別タブの承認ポータル）の承認・差し戻し・2 稿目差分再審査・Word 変更履歴出力まで通しで実演・運用できる。
4. **1〜2 業界で実務レベルの深さを証明し、フォーム型基準管理＋実 Word 赤入れ PoC 評価で横展開する**: 不動産広告（#1 フラッグシップ）と法令・約款（#2 プライマリ）を実務耐性ルール数へ引き上げ、法務/業務担当者が正規表現を書かずに組織共有ルールを作れる。

### 非ゴール（今回のスコープ外）
- **Word アドイン / Microsoft 365 Copilot 宣言型エージェントの開発（案 B）**: ユーザー判断により見送り。まずは Web ワークベンチ単体で実務・PoC 価値を完結させる。
- **旅行マーケティング AI パイプライン（4IQ ショーケース）の新機能追加**: コードと動作は維持したまま独立 URL へ分離するのみ。
- **OCR / 画像内テキスト解析（スキャン PDF・チラシ画像内の文字認識）**: 今回のスコープ外。従来通り「画像のみ・テキスト未抽出領域」はカバレッジ開示で正直に「審査対象外」と明示する。
- **電子署名法準拠の認定タイムスタンプ / PKI 証明書基盤**: 今回は Key Vault 管理のオプション HMAC-SHA256 署名キーによる改ざん検知強化までとする。

### アンチゴール（技術的に動いても失敗とみなす状態）
- LLM の推測結果を「確定違反」「法令保証」として見せたり、一括自動採用を許可してしまうこと。
- 正本突合でキー未一致の行を推測マッチさせ、別物件・別商品の数値を誤って置換候補に出すこと。
- 判定に使っていない外部サービス（Foundry IQ 等）のバッジを飾りとして表示し続けること。
- 既存の Cosmos DB 案件・会話履歴・旅行 4IQ ショーケース（PR #11/#12 で検証済み）を破壊すること。

---

## 3. 制約条件

- **公開リポジトリ規律**: ソース・設計書・サンプルファイル・テストに本番ホスト名・テナント ID・サブスクリプション ID・シークレットを一切含めない。
- **インフラ / ストレージ**: Azure Container Apps（East US 2）＋ APIM（`/app` プレフィックス経由）、Cosmos DB（1 アイテム 2MB 上限・ETag CAS）＋ 50MB Office 原本用 Blob Storage（ローカルは SQLite WAL）。
- **認証モデル**: Entra ID（delegated JWT）と匿名デモ（`tm_session_id` Cookie）の両立。ただし 2 人承認の職務分掌（`approver != creator`）は Entra ID モードで厳格強制し、匿名デモ時は承認者名別入力＋明示ラベル（`reviewer_link_demo`）で誠実に区別する。
- **パッケージ / ツール規約**: Python 3.14 (`uv`) / React 19 + TypeScript + Tailwind v4 (`npm`) / テスト（pytest + Vitest + Playwright E2E）＋ `rubber-duck` レビュー必須。

---

## 4. 検討したアプローチと選択理由

| アプローチ | 概要 | トレードオフ | 採否 |
|---|---|---|---|
| **案 A: 審査プロダクト本気化** | 旅行 4IQ と営業ツールを別 URL へ分離し、審査ワークベンチに二層審査・正本突合・2 人承認・重点 2 業界深掘り・フォーム型組織 Pack・実 Word PoC 評価を実装 | 既存資産（OOXML パッチ・計算機・承認ポータル）を最大活用し、単体 Web アプリのまま顧客の実資料と PoC 予算獲得に耐える品質へ到達できる | **採用** |
| **案 B: Word アドイン / Copilot 埋め込み型** | エンジンを Word アドイン・Copilot 宣言型エージェントへ移植し Web UI を管理専用へ後退 | 「別アプリへのアップロード」摩擦は消えるが、マニフェスト配布・テナント管理者承認の壁が高く、顧客前での即時デモ・PoC 立ち上げ速度を落とす | **不採用**（ユーザー判断） |
| **案 C: 2 アプリ分離のみ（軽量整理）** | UI 分離と LLM 既定 ON のみ実施し、正本突合・2 人承認・ルール深掘りは行わない | 工数は最小だが「浅い正規表現＋1 人自己承認」の根本弱点が残り、商談の決め手にならない | **不採用**（案 A の Phase 7A に包含） |

---

## 5. アーキテクチャおよびフェーズ別詳細設計

実装リスクを抑え、各フェーズ終了ごとに本番デプロイ＋実ブラウザ E2E 検証可能な **3 フェーズ構成（Phase 7A / 7B / 7C）** で進める。

---

### Phase 7A: 分離・引き算（Delete & Simplify）

#### 7A-1. URL ルーティングと製品面の完全分離
1 リポジトリ・1 コンテナのまま、**利用者の役割ごとに URL エントリを分離**する。

| URL | 役割 | 表示される要素 | 表示されない要素 |
|---|---|---|---|
| **`/`**（既定） | **日常業務向け「根拠付き文書審査ワークベンチ」** | 審査ワークベンチ本体のみ（業種選択・取込・赤入れ・採否・承認回付・出力・表示設定） | 旅行制作タブ、「商談・管理」ボタン、Pack Studio / PoC / ROI / 構成図 / デモ台本 |
| **`/?admin=1`**（`?presenter=1` / `?demo=1` をエイリアス維持） | **管理者・SE 提案モード** | `/` の全機能 ＋ 基準管理（Pack Studio）・PoC 評価センター・ROI 試算・Azure 構成図・3 分デモ台本・モデル切替 | 旅行制作タブ（独立 URL への案内リンクのみデモ台本内に配置） |
| **`/?mode=showcase`**（`?mode=pipeline` をエイリアス維持） | **Microsoft 4IQ マルチエージェントショーケース（旅行企画）** | 既存の旅行企画パイプライン UI 一式（4IQ タイル・Work IQ・上司承認・最新画像モデル 8 種） | 審査ワークベンチとの混在タブ（誤解を防ぐため単独ショーケースとして完結） |
| **`/?review_case_id=<id>#reviewer_token=<tok>`** | **審査者・承認者専用ポータル**（Phase 7B で追加） | 対象案件の赤入れ・差分・正本根拠・承認/差し戻しフォームのみ | 他案件一覧・作成者向け設定 |

- **ヘッダー簡素化**: `/` のトップヘッダーは「**根拠付き文書審査ワークベンチ**」「案件切替」「対象基準（パック）選択」「表示設定（言語・テーマ）」の 1 行に整理する。
- **旅行側からのクロスアプリ引き継ぎボタン削除**: 審査エンジン二重化（旅行側 `NG_EXPRESSIONS` vs ワークベンチ側 `travel.json`）による矛盾をなくすため、既定 UI のハンドオフ導線を削除する。

#### 7A-2. 飾りテレメトリの削除と既定パック再編
- **`_prefetch_foundry_iq_for_pack` の呼び出し削除**（`src/workbench.py`）:
  - 現行では原稿冒頭 160 字を旅行用 `regulations-kb` に送信し、結果を捨てて（`used_in_verdict=False`）バッジだけ出していた。これを審査実行パスから削除し、データ送信リスクと誤解を根絶する。
  - 審査案件の `evidence_sources` には、**実際に判定に寄与したソースのみ**（`deterministic`, `master_data`, `custom_regulation`, `llm_contextual`, `egov_law`）を記録する。
- **日常 UI の Web IQ トグル削除**: ワークベンチの既定 UI から `enable_web_iq` トグルを削除する（バックエンド API パラメータは後方互換のため既定 `False` のまま維持）。
- **既定 Domain Pack の再編**:
  - 既定パックを **`real_estate`（不動産広告審査）** に変更する（第 2 プライマリ: `legal_regulatory`［法令・規程・約款］）。
  - MS 社内向けの **`proposal_review`** は既定リストから外し、`?admin=1` または「テンプレート」内（明示ラベル: `社内提案書テンプレート`）へ移動する。
  - 他の 5 パック（`retail_cpg`, `manufacturing`, `insurance_fin`, `travel`, `proposal_review`）は UI 上で「**重点パック（実務対応）**」と「**業種テンプレート（参考・カスタマイズ前提）**」の 2 グループに明確に分離する。

#### 7A-3. 日常ワークフローと出力・用語の簡素化
- **サンプル体験の 1 クリック化**: 「サンプルで体験」クリック時に即審査実行（ファイルドロップと同じ 1 ステップ挙動に統一）し、完了直後に赤入れビューを表示する（※実物 `.docx` 原本＋物件台帳 `.xlsx` への差し替えは、構造化正本突合が揃う Phase 7B/7C で投入し、初回から Word 書式維持＋変更履歴を 1 クリックで実演可能にする）。
- **既定ビューを「赤入れビュー (`visual`)」へ変更**: 審査完了直後は plain text の `original` ではなく赤入れハイライト表示を初期表示する。原文・修正版・差分は詳細切替トグルへ集約する。
- **出力ボタンを 2 本へ絞る**:
  - 主出力 ①: **「Word で出力（変更履歴付き）」**（`.docx` 原本ありは書式維持＋Word Track Changes、テキスト入力は赤入れ `.docx`）
  - 主出力 ②: **「Excel 指摘対応表」**（`.xlsx`：サマリ・指摘一覧・正本突合・監査証跡）
  - その他の形式（`.pptx`, `.md`, 書式維持クリーン原本）は「その他の形式 ▾」へ格納（API は全形式互換維持）。
- **業務語への統一**（`frontend/src/lib/i18n.ts`）:
  - 「Pack ルール」→「審査基準」、「局所反映」→「修正を反映」、「rev.N」→「第 N 版」、「Foundry AI 文脈補助」→「AI 言い換え・文脈チェック」、「審査対象外あり」→そのまま維持（誠実さの核）。

#### 7A 画面スケッチ（日常画面 `/`）

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ 根拠付き文書審査ワークベンチ   [不動産広告 ▾]   [案件履歴 (3) ▾]   [表示設定] │
├──────────────────────────────────────────────────────────────────────────┤
│ ① 原稿・正本を取込  →  ② 審査・採否（確定 / AI候補）  →  ③ 承認依頼  →  ④ Word出力 │
├───────────────────────────────────┬──────────────────────────────────────┤
│ [赤入れ表示] (差分) (対象外: 1件)   │ 指摘一覧  確定: 5件  |  AI候補: 3件   │
│                                   │ ──────────────────────────────────── │
│ # パークテラス中原 販売図面         │ [高][確定][正本不一致]               │
│ 駅近の [完全な住環境]！            │ 徒歩5分 → 正本道路距離640mは「徒歩8分」│
│ 交通: 武蔵小杉駅 [徒歩5分]         │ 根拠: 物件台帳.xlsx Sheet1!E4        │
│ 専有面積: 66.0㎡（[約25.0坪]）     │ [ 徒歩8分 に修正を採用 ]  [ 却下 ]    │
│ 販売価格: [8,780万円]（税込）      │ ──────────────────────────────────── │
│                                   │ [高][AI確認候補]                     │
│                                   │ 言い換えによる元本・価値保証の示唆    │
│                                   │ [ 修正文を入力して採用 ]  [ 却下 ]    │
│ ── ヘッダー・フッター・脚注（検査済）│                                      │
│ [フッター] 免許番号: 国土交通大臣…  ├──────────────────────────────────────┤
│                                   │ [ 修正を反映 ]  [ 承認者へ回付 → ]    │
│                                   │ [ Word変更履歴で出力 ] [ Excel対応表 ] │
└───────────────────────────────────┴──────────────────────────────────────┘
```

---

### Phase 7B: 実務コア刷新（二層審査・構造化正本突合・2 人承認回付）

#### 7B-1. Word 抽出範囲の拡張（ヘッダー / フッター / 脚注 / テキストボックス）
広告・契約審査で最も重要な免責・※注記・免許番号が置かれやすい Word 領域を審査対象に含める（`src/workbench.py`）。

- `_extract_docx_text(raw: bytes)` を拡張し、本文（段落・表）に加えて以下をタグ付き行として抽出する:
  - セクションヘッダー・フッター（重複除去、`[ヘッダー]` / `[フッター]` プレフィックス）
  - 脚注（`word/footnotes.xml`、`[脚注]` プレフィックス）
  - 図形内テキストボックス（`<w:txbxContent>`、`[テキストボックス]` プレフィックス）
- `ReviewCoverageSummary.exclusions` から「ヘッダー・フッター・脚注・テキストボックスは審査対象外」を削除し、**実際に検査できた領域件数**を明示する（画像内文字のみ対象外として残す）。
- `workbench_office_patch.py` のパッチ対象は引き続き本文段落・表に限定し、ヘッダー/フッター/脚注への指摘が採用された場合は `office_patch_audit.unmapped_finding_ids` へ正直に記録して承認時・出力時に担当者へ明示する（原本 XML の破損を防ぐ安全設計）。

#### 7B-2. 二層審査エンジン（Deterministic + Full-Document Chunked LLM、既定 ON）
「決定的エンジン（確定）」と「全文チャンク LLM（AI 確認候補）」を明確に二層化する。

- **データモデル追加**（`ReviewFinding` in `src/workbench.py`、後方互換デフォルトあり）:
  - `detection_tier: Literal["deterministic", "master_data", "llm_candidate"] = "deterministic"`
  - `confidence: Literal["high", "medium", "low"] | None = None`（LLM 候補のみ設定）
  - `master_citation: MasterCellCitation | None = None`（正本突合指摘のみ設定：`filename`, `sheet_name`, `cell_ref`, `record_key`, `field_name`, `expected_value`, `observed_value`）
- **Layer 2（全文チャンク LLM 審査）の仕様刷新**（`_run_foundry_llm_contextual_review`）:
  - **既定値変更**: `enable_llm_review` の既定値を **`True`** に変更（Foundry 未接続時は自動的に決定的ルール＋正本突合のみで完走し、`EvidenceSourceRecord(state="fallback")` で誠実に明示。テストや高速回帰では `enable_llm_review=False` で明示スキップ可）。
  - **全文チャンク分割**:
    - 従来の「先頭 200 行 / 6,000 字 / 最大 5 件」制限を撤廃。
    - 文書を行番号付きで **1 チャンク最大 150 行・4,500 字（15 行オーバーラップ）** に分割、上限 **20 チャンク（約 90,000 字）** まで全文検査する。
    - `asyncio.Semaphore(4)` による並列実行＋全体タイムアウト **60 秒**（超過時は完了チャンクのみ採用し、未完了チャンク範囲を `coverage.exclusions` に明記）。
    - チャンクごとに `check_prompt_shield` を実施（危険チャンクのみスキップし、他チャンク・Layer 1 決定的審査は継続）。
  - **検出精度と安全性**:
    - プロンプトには Pack の `regulations_summary`・既存ルールカテゴリ一覧（言い換え検出の観点）・持ち込み規程・未自動判定規程（`unverified_rules`）を渡す。
    - 各チャンク最大 6 件・文書全体最大 25 件。オーバーラップ区間の重複は `(line_number, normalized_excerpt)` で統合し、Layer 1 既存指摘と同一行・同一箇所（文字範囲が重複）のものは Layer 1 を優先して除外。
    - 出力 JSON に `suggested_replacement`（任意）を許容するが、**常に `requires_evidence=True`, `detection_tier="llm_candidate"`** とし、一括自動採用（`bulk_update_finding_decisions`）の対象外とする（人が確認して個別採用 or 修正入力する設計）。
    - 行位置解決は厳密部分一致 → NFKC 正規化一致の順で行番号・`match_start`/`match_end` を実原文へ写像し、一致しない場合のみ文書全体注記とする。

#### 7B-3. 構造化正本突合エンジン（`src/workbench_master_reconcile.py` 新規）
顧客が実務で最も価値を感じる「**正本（物件台帳 / 価格表 / 商品マスター）との決定的突合**」を独立モジュールとして実装する。

- **入力**:
  - 案件作成・アップロード（`POST /api/workbench/cases/upload`）および既存案件への追加（`POST /api/workbench/cases/{case_id}/master-data`）で、任意で **正本ファイル（`.xlsx` / `.csv`、上限 5MB・最大 2,000 行）** を添付可能にする。
  - パース後の構造化データ（ヘッダー行・正規化済みキー列・行データ・セル座標マップ）を `ReviewCase.master_dataset`（Cosmos 2MB 制限保護のため、案件ドキュメントには**突合に使用した対象行とヘッダーメタデータのみ最大 50KB** を保存し、全行は原本同様に `workbench_binary_store` に保管）として保持する。
- **厳格なレコード同定（誤マッチ禁止の設計原則）**:
  - 列名のエイリアス辞書（日本語・英語）により以下を自動認識する:
    - **識別キー列**: `物件ID`, `物件コード`, `物件名`, `マンション名`, `商品コード`, `SKU`, `商品名`, `プラン名`, `プランID`
    - **突合対象フィールド**:
      - 価格系: `販売価格`, `価格`, `税込価格`, `賃料`, `定価`, `単価`
      - 面積系: `専有面積`, `土地面積`, `建物面積`, `面積(㎡)`
      - 距離・徒歩系: `道路距離`, `駅距離(m)`, `徒歩分数`
      - 条件・属性系: `取引態様`, `免許番号`, `情報公開日`, `次回更新予定日`, `割引上限(%)`, `型番`, `仕様書Rev`
  - **レコード同定・適用範囲ルール（Builder Check 反映・誤置換防止）**:
    1. 原稿中に識別キー（ID / SKU / 物件名）が**一意に一致する 1 行**だけを対象レコードとして確定する（従来の `BYOD-PRICE` のような「金額が近いから突合」は絶対にしない）。
    2. 複数行が一致（曖昧）または 0 行一致の場合は、突合ミスを防ぐため `MASTER-KEY-AMBIGUOUS` / `MASTER-KEY-NOT-FOUND` の確認指摘（`severity="medium"`, `requires_evidence=True`, 置換案なし）を出し、UI から対象レコードを手動選択して再審査できるようにする（`selected_master_row_index` パラメータ）。
    3. **適用範囲の限定（複数物件・複数商品原稿対策）**: 対象レコードの識別キー（物件名・物件ID・SKU・商品名）が出現するセクション（直近の見出し〜次の同レベル見出し、見出しがない場合は前後 ±15 行）に突合範囲を限定する。文書内に他レコードの識別キーが存在しない単一物件原稿のみ文書全体を対象とする。複数物件・複数商品が混在しセクション帰属を一意に確定できない価格・距離・面積は、自動置換案を出さず `MASTER-SCOPE-AMBIGUOUS`（確認専用）とする。
    4. **既存計算機（`calculators.py`）との競合解消**: 同一行・同一文字範囲で正本突合（`MASTER-WALK-MISMATCH` / `MASTER-AREA-MISMATCH`）と計算チェック（`RE-CALC-*`）の両方が発火した場合は、正本セル座標を持つ正本突合指摘を優先し、重複する `RE-CALC-*` を自動抑制する（正本に道路距離・面積がない場合のみ従来の `RE-CALC-*` が稼働）。
- **フィールド別決定的突合 & 派生検算**:
  - **価格不一致（`MASTER-PRICE-MISMATCH`）**: 原稿内の価格表記と正本セル値（万円・円単位を統一比較）が異なる場合、`high` 指摘＋正本セル値への `suggested_replacement`＋セル座標（例: `物件台帳.xlsx / Sheet1!F4`）を提示。
  - **面積不一致＆坪換算検算（`MASTER-AREA-MISMATCH`）**: 原稿の ㎡ が正本と不一致、または正本 ㎡ から算出した坪数（`㎡ / 3.305785`）と原稿の坪数が 3% 超乖離している場合に指摘。
  - **道路距離＆徒歩分数検算（`MASTER-WALK-MISMATCH`）**: 原稿に道路距離が書かれていなくても、**正本の道路距離（m）から `ceil(m / 80)` を自動算出**し、原稿の「徒歩 N 分」と不一致なら `high` 指摘＋「徒歩 M 分」置換案を提示（従来の同一行制約を突破！）。
  - **属性不一致（`MASTER-ATTR-MISMATCH`）**: 取引態様（売主/媒介等）・免許番号・情報公開日・次回更新予定日・型番が正本と不一致または未記入（`TBD` 等）なら、正本セル値をそのまま置換案に提示。
  - **情報鮮度チェック（`MASTER-DATE-STALE`）**: 正本または原稿の次回更新予定日が現在日付を過ぎている場合（おとり広告リスク）、`high` 指摘を出す。
- **既存 `BYOD-PRICE` の安全化**: 正本ファイル添付時は自由記述規程側の曖昧な `BYOD-PRICE` を無効化し、構造化正本突合を一本化する。自由記述規程のみのケースでも、商品名/キーワードが同一行に共存しない価格候補は「要確認（置換案なし）」へ安全化する。

#### 7B-4. 2 人承認回付ワークフロー（Maker-Checker Separation of Duties）
旅行パイプライン側の `ManagerApprovalPage` の設計（URL フラグメントトークン＋定数時間比較＋Logic Apps/共有リンク両対応）を、審査ワークベンチの正式な「作成者 → 審査者/承認者」ワークフローへ実装する。

- **案件ステータス遷移**:
  ```text
  draft → reviewed → applied → pending_review ──(承認者: 承認)──→ approved
                         ↑            │
                         └──(承認者: 差し戻し → 作成者が修正/2稿目取込)── returned
  ```
- **データモデル拡張**（`ReviewCase`）:
  - `status`: `Literal["draft", "reviewed", "applied", "pending_review", "returned", "approved"]`
  - `review_request: CaseReviewRequest | None`（内部保存、`public_dict()` ではトークンハッシュを秘匿）:
    - `request_id: str`
    - `requested_by_id: str`, `requested_by_name: str`
    - `reviewer_email: str`（任意・通知先）
    - `reviewer_token_sha256: str`（平文トークンは発行レスポンス時のみ 1 回返却し、DB には SHA-256 ハッシュのみ保存！）
    - `submitted_revision: int`, `submitted_document_sha256: str`
    - `request_comment: str`, `requested_at: str`, `expires_at: str`（既定 7 日間）
    - `delivery_mode: Literal["manual", "workflow"]`
    - `round_trip_count: int`（何回目の回付か）
  - `review_decisions: list[ReviewReturnRecord]`（差し戻しコメント・版・日時・審査者名の履歴）
  - `ApprovalRecord` 拡張:
    - `approver_auth_mode: Literal["delegated", "reviewer_link_delegated", "reviewer_link_demo", "local_demo"]`
    - `hmac_signature: str = ""`（環境変数 `WORKBENCH_AUDIT_HMAC_KEY` 設定時に `HMAC-SHA256(key, record_hash)` を付与し、DB 書込権限者によるハッシュ単独改ざんを検知可能にする）
    - `approved_office_binary_sha256: str = ""`（原本書式維持出力の SHA-256 を承認時に確定記録し、提出ファイル同一性検証 API `POST /api/workbench/cases/{case_id}/verify-artifact` で「承認版と一致するか」をバイナリ照合可能にする！）
- **API エンドポイント & 状態ロック・権限・提出版固定ルール（Builder Check 反映）**（`src/api/workbench.py`）:
  - **Cosmos DB パーティション解決（`/user_id` 分割との両立）**: `request-approval` 時に専用ルックアップレコード `wb-review-token-<token_sha256>`（パーティションキー `user_id = "__review_token__"`、保持情報: `case_id`, `owner_id`, `request_id`, `created_by_auth_mode`, `expires_at` のみ）を保存（SQLite は `workbench_review_tokens` テーブル）。ポータル API は `X-Reviewer-Token` の SHA-256 で `owner_id` を O(1) 特定し、作成者のパーティションから案件を読み出す。決裁・取下げ時に即削除する。
  - **回付中（`pending_review`）の完全ロックと取下げ・期限切れ**:
    - `status == "pending_review"` の間は、採否変更・局所適用・再審査・非破壊再検査（`revision` を進めるすべての更新）を **HTTP 409 (`CASE_LOCKED_PENDING_REVIEW`)** で拒否し、`submitted_revision` / `submitted_document_sha256` を固定する。
    - 作成者は **`POST /api/workbench/cases/{case_id}/withdraw-approval`** でいつでも取下げ可能（トークン即削除・`status = "applied"` へ復帰）。修正して再回付する場合は取下げ後に修正・再適用・新規 `request-approval` を行う。
    - 期限切れ（`now > expires_at`）時はポータル API が **HTTP 410 (`REVIEW_TOKEN_EXPIRED`)** を返し、作成者画面から取下げまたは再回付できる。
  1. `POST /api/workbench/cases/{case_id}/request-approval`:
     - 前提条件: `approve_review_case` と同一のゲート（適用済・衝突なし・未記入プレースホルダーなし・Office 反映検証済・未解決 High / Office 例外確認済）を**回付前にも検証**し、不備のある原稿を審査者へ回させない。
     - 32-byte urlsafe `reviewer_token` を生成し、ハッシュとルックアップレコードを CAS 保存、`status = "pending_review"` へ遷移。
     - `WORKBENCH_APPROVAL_TRIGGER_URL` 設定時は Logic Apps / Teams へ非同期通知（失敗時は自動で `delivery_mode="manual"` へフォールバック）、共有 URL `https://<base>/?review_case_id=<case_id>#reviewer_token=<token>` をレスポンスへ 1 回だけ返す。
  2. `GET /api/workbench/cases/{case_id}/review-portal`:
     - ヘッダー `X-Reviewer-Token` を SHA-256 照合（`hmac.compare_digest`）＋期限検証＋`status == "pending_review"` 検証。
     - **Entra 案件の閲覧認証**: `created_by_auth_mode == "delegated"`（Entra ID 作成案件）の場合、**閲覧時も同一テナントの Entra ID 認証を必須**とする（HTTP 401/403、リンク漏洩のみでの匿名閲覧を禁止）。匿名デモ作成案件（`local_demo`）のみトークン単独閲覧を許可。
     - 案件の赤入れ表示用データ・前後差分・採否結果・正本引用・カバレッジ開示・未解決 High / Office 未反映例外一覧・過去差し戻し履歴を返す（`Cache-Control: no-store`）。
  3. `POST /api/workbench/cases/{case_id}/review-portal/decision`:
     - リクエスト: `decision: Literal["approve", "return"]`, `comment: str`（差し戻し時、および未解決 High / Office 例外ありでの承認時は必須）, `reviewer_name: str`, `acknowledge_open_high: bool = False`, `acknowledge_office_exceptions: bool = False`。
     - **職務分掌と承認者側の例外再確認の強制**:
       - Entra ID 作成案件（`created_by_auth_mode == "delegated"`）では **同一テナントの Entra ID 認証を必須**とし、`caller.oid == case.review_request.requested_by_id` の場合は **常に HTTP 403 (`SELF_APPROVAL_FORBIDDEN`)** で拒否する。
       - 匿名デモ作成案件（`local_demo`）では作成者とは異なる承認者名の入力を必須とし、`approver_auth_mode = "reviewer_link_demo"` として監査記録へ明記する。
       - 未解決 High 指摘または Office 未反映例外が残っている場合、作成者確認の有無にかかわらず **承認者自身の `acknowledge_open_high` / `acknowledge_office_exceptions` と理由コメント**がなければ HTTP 400 で拒否する。
     - `approve` 時: 提出用クリーン成果物（原本 Office ありならパッチ済み原本バイナリ、テキスト案件なら修正後 UTF-8 テキスト）を**承認確定時点で 1 回だけ生成して `workbench_binary_store` に不変保存**し、その `approved_artifact_sha256` と `ApprovalRecord` ハッシュチェーン＋オプション HMAC 署名を記録、`status = "approved"`・トークン即削除。承認後の「提出用原本ダウンロード」は再生成せず固定保存バイナリをそのまま返す（Word 変更履歴 `.docx` はレビュー確認用として位置づけ、提出版同一性保証の対象は固定保存したクリーン提出版に一本化）。
     - `return` 時: `review_decisions` へ差し戻し理由を記録、`status = "returned"`・トークン即削除。作成者画面へ差し戻し理由バナーを表示する。
  4. `POST /api/workbench/cases/{case_id}/upload-revision`:
     - `returned` または `applied` / `reviewed` 状態で、作成者が Word 上で修正した **2 稿目ファイル（`.docx` 等）を再アップロード**できるエンドポイント。
     - **未承諾の変更履歴拒否**: アップロードされた `.docx` に未承諾の `<w:ins>` / `<w:del>` が残存している場合は **HTTP 400 (`UNACCEPTED_TRACK_CHANGES`)** で明示拒否し、「Word で変更履歴をすべて承諾してから 2 稿目をアップロードしてください」と案内する（書式維持パッチャーの安全原則を維持）。
     - **世代保持と削除**: 原本バイナリは `workbench_binary_store` で `{case_id}/rev-{n}.{ext}` として直近最大 5 世代保持し、案件削除時に全世代と正本バイナリ・固定承認版を一括削除する。`revision_diff` は直前提出版本文（初回提出前は前版修正本文）vs 新 2 稿目本文で算出し、新 2 稿目本文に対して自動再審査（Layer 1 + Layer 2）を実行する。
  5. `POST /api/workbench/cases/{case_id}/verify-artifact`:
     - 提出直前のファイル（`.docx` 等）をドロップすると、承認時に不変保存した `approved_artifact_sha256` とバイナリ照合し「承認版と完全一致 / 承認後に改変あり」を即判定する。
- **既存単独承認（`POST /api/workbench/cases/{case_id}/approve`）との整合（矛盾解消）**:
  - 2 人承認ポータル（`review-portal/decision`）では、Entra ID 案件での自己承認を**設定値によらず常に禁止**する。
  - 既存単独承認 `/approve` は、環境変数 **`WORKBENCH_REQUIRE_DUAL_APPROVAL=true`**（本番エンタープライズ推奨）時は Entra ID 案件での呼び出しを **HTTP 403 (`DUAL_APPROVAL_REQUIRED`)** で禁止する。既定 `false`（単一アカウント検証・デモ環境用）時のみ、UI の補助メニュー（「単独承認［例外・デモ用］」）から実行でき、`approver_auth_mode` に単独例外である旨を明示記録する。

---

### Phase 7C: 重点業界深掘り・フォーム型組織基準管理・実ファイル位置一致 PoC 評価

#### 7C-1. 重点 2 業界の実務耐性パック刷新
- **#1 フラッグシップ: `real_estate` v2.0.0（不動産広告・販売図面審査）**
  - パターンルールを現行 4 本 → **20 本以上**＋必須項目 **6 項目**＋決定的計算チェック **4 系統**（徒歩 80m/分・坪換算・利回り整合・更新期限鮮度）へ拡充:
    - 特定用語（第 18 条）の例外語句精密化（完全予約制・完全分煙等の誤検知防止）
    - 断定的判断・煽り表現・二重価格/比較対照価格（旧価格の公表時期・期間条件なし）
    - 建築条件付土地の必須明示漏れ、再建築不可・セットバック・傾斜地・高圧線下・市街化調整区域の特定事項軽視
    - 投資用物件の表面利回り/想定利回りの前提条件（満室想定・経費控除前）漏れ
    - 新設予定駅・商業施設の開業予定時期/出典未明記
    - 写真・CG パース・モデルルーム家具の注記漏れ
    - 徒歩・バス（運行本数・所要時間）・車所要時間の表示基準違反
    - バルコニー・ロフト面積の専有面積混入、免許番号の正規形式検証（`国土交通大臣(N)第NNNNN号` 等）
  - **実物原本サンプルの同梱**（`data/workbench_samples/real_estate/`）:
    - `sample_brochure_draft.docx`（見出し・表・フッター・注記を含むリアルな販売図面 Word 原本）
    - `sample_property_master.xlsx`（5 物件の物件台帳：物件ID・物件名・道路距離・専有面積・販売価格・取引態様・免許番号・情報公開日・次回更新予定日）
    - 「サンプルで体験」1 クリックで、これら 2 ファイルを実アップロード経路と完全に同じコードで取り込み、**台帳突合 → 二層審査 → Word 原本変更履歴出力 → 2 人承認ポータル** までを本物データで実演できる。
- **#2 プライマリ: `legal_regulatory` v2.0.0（法令・社内規程・利用規約審査）**
  - ルールを現行 7 本 → **15 本以上**＋必須項目 **5 項目** へ拡充（消費者契約法 8/8の2/9/10 条、個人情報保護法 17/21/27/28［外国第三者提供］/32 条、特商法 11/12の6 条、民法 548 条の 4、フリーランス新法/下請法の基本支払期日・書面明示、旧法令名称）＋ e-Gov 現行本則照合。
  - 実物サンプル `data/workbench_samples/legal_regulatory/sample_terms_draft.docx` を同梱。
- **既存 5 テンプレートパックの誤検知修正**:
  - `insurance_fin`: 「元本保証ではありません」「元本を保証するものではありません」の否定形を除外。
  - `travel`: 「子ども無料（未就学児1名まで）」等の条件付き記載の誤検知を緩和。
  - `proposal_review`: 「完全閉域ではありません」の否定形を除外。

#### 7C-2. 組織共有・フォーム型基準管理（Pack Studio v2）
- **フォーム型ルールビルダー**（`frontend/src/components/PackStudioModal.tsx` ＋ `src/pack_studio.py`）:
  - 法務・業務担当者が正規表現を一切書かずにルールを作成・保守できる 5 種類の構造化フォームを主 UI とする:
    1. **禁止表現**: 対象語句リスト＋除外する正当語句（否定表現・例外）＋修正案内 → バックエンドの安全なコンパイラ（`compile_structured_rule`）が決定的に ReDoS 安全な正規表現を生成。
    2. **必須記載**: 項目名＋必須グループ（例: 日付形式・事業者名・窓口）→ `RequiredItemRule` へ変換。
    3. **数値・割引上限**: 項目名＋上限値（例: 割引 20% まで）→ 決定的数値検査ルールへ変換。
    4. **正本突合列マッピング**: 正本 Excel のキー列名・比較対象列名・許容誤差。
    5. **AI 文脈チェック観点**: 自由記述の判断観点（Layer 2 LLM のチェックリストへ注入、正規表現不要）。
  - 既存の正規表現直接編集は「詳細設定（正規表現）」アコーディオン内に残し後方互換を維持。
- **組織共有スコープ（Builder Check 反映・非公開境界と ID 衝突防止）**（`src/pack_studio_store.py`）:
  - カスタム Pack に `scope: Literal["private", "organization"] = "private"` を追加。
  - **認証境界（匿名非公開）**: 組織共有 Pack（`owner_id = "__org__"`）は **Entra ID 認証済みユーザー（`auth_mode == "delegated"`）のみに返却・審査適用**する。匿名ユーザー（Cookie 認証）には `/api/domains`・案件作成のどちらでも組織共有 Pack を一切返さず、公開 URL 経由での社内規程・サンプル漏洩を防ぐ。
  - **ID 衝突の構造的防止**: 組織共有 Pack の `pack_id` は **`org-` プレフィックスを必須**（例: `org-real-estate-2026`）とし、個人 Pack では `org-` プレフィックスを禁止する。これによりビルトイン / 組織共有 / 個人 Pack 間で ID が衝突せず、案件作成時の `domain_id` 解決が常に一意になる。
  - 組織共有 Pack の作成・更新・削除は、環境変数 `WORKBENCH_PACK_ADMIN_OIDS`（または Entra アプリロール `Workbench.PackAdmin`）を持つ認証済み管理者のみ許可し、変更履歴（`published_by`, `published_at`, `changelog`）を保存する。

#### 7C-3. 実ファイル位置一致 PoC 評価センター（`src/workbench_benchmark.py` v2）
- **既存 PoC ゲートとの明確な分離（Builder Check 反映）**:
  - 既存の Excel 構造化ベンチマーク（`evaluation_mode = "customer_poc"`：ルール ID 集合再現率 ≥ 90% かつ 正常対照誤報 0）は後方互換と既存回帰テスト維持のため完全温存する。
  - 新設する **「実 Word 赤入れギャップ診断」** は別モード（`evaluation_mode = "docx_redline_gap"`）として定義し、ルール ID 未確定の段階でも実ファイルからそのまま計測できる専用レポートを返す。
- **位置別・出現回ベースの厳格指標**:
  - **位置一致再現率（Location-aware Recall）**: 正解スパン（±2 行許容または抜粋語句の重複）と 1 対 1 突合して計測。
  - **重大（High）見逃し件数**: 担当者が重大度を付与済みのスパンについて High 見逃し件数を個別集計（未付与スパンは `severity = "unknown"` として別枠計上し、合否を勝手に歪めない）。
  - **Layer 1（確定）vs Layer 1+2（二層）の比較モード**: `include_llm: bool = False`（既定は高速決定的評価、チェック ON で二層評価も実測可能）。
- **実 Word 赤入れファイルからの正解自動抽出**（`POST /api/workbench/benchmarks/extract-docx-ground-truth`）:
  - 顧客が普段使っている「法務の赤入れ済み `.docx`（Word 変更履歴 `<w:del>`/`<w:ins>` またはコメント `word/comments.xml` を含むファイル）」をそのままアップロードすると:
    1. 変更前テキスト（赤入れ前の原本状態）を復元し、
    2. 変更履歴・コメントの該当行・抜粋・法務コメント文を **正解スパン候補（`GroundTruthSpan`: `line_number`, `excerpt`, `reviewer_comment`, `expected_rule_id: str | None`, `severity: "high"|"medium"|"low"|"unknown"`）** として自動抽出（担当者が画面上で任意に重大度・対応ルール ID を確認/補正可能）、
    3. ワークベンチで審査して位置突合し、**「Layer 1 確定ルールで検出済」「Layer 2 AI 候補で検出済」「未カバーの差し戻し理由（→ Pack ルール追加バックログ）」** の 3 分類レポートを自動生成する。

---

## 6. セキュリティ・監査・データ境界の設計原則

1. **データ送信の完全透明性**:
   - 飾り Foundry IQ 照会を削除するため、Layer 1 のみ（LLM OFF）では原稿本文が一切外部 AI サービスへ送信されない。
   - Layer 2（LLM ON）ではチャンク単位で Prompt Shield 検査を必須とし、`<document>` 内の命令上書きを無害化する。
   - e-Gov 法令 API v2 へ送信するのは Pack 定義済みの許可法令 ID（allowlist）のみであり、原稿本文・正本データ・顧客規程は一切送信しない。
2. **承認トークンと職務分掌**:
   - `reviewer_token` は 32-byte urlsafe 乱数、URL フラグメント（`#reviewer_token=...`）で配布、DB には SHA-256 ハッシュのみ保存、API はヘッダー `X-Reviewer-Token` のみ受理、ワンタイム使用で自動失効、7 日 TTL。
   - Entra ID 認証時は作成者 OID と承認者 OID の一致を HTTP 403 で拒否。
3. **原本・正本ファイル安全性**:
   - `.xlsx` / `.docx` ともに既存の ZIP bomb 検査・ファイルサイズ上限・Excel 数式インジェクション防御（`_safe_excel_text`）を適用。正本突合で生成する置換テキストにも XML 制御文字サニタイズを適用。
4. **Cosmos DB 2MB 上限保護**:
   - 正本バイナリ・原本バイナリ・再提出 2 稿目バイナリはすべて既存の `workbench_binary_store`（Blob Storage / SQLite）へ逃がし、Cosmos DB の案件ドキュメントにはメタデータ＋突合済み行（最大 50KB）のみ保持する。

---

## 7. ビルダーに委ねる事項（What's Left to the Builder）

- React コンポーネントの具体的なファイル分割（例: 承認ポータル画面 `WorkbenchReviewPortal.tsx`、正本アップロードカード、フォーム型ルールビルダーのサブコンポーネント分割）。
- 既存ユニットテストのうち `proposal_review` を既定パックと仮定しているテスト・Foundry IQ プレフェッチを前提とするテストの移行整理。
- サンプル Word ファイル（`sample_brochure_draft.docx`, `sample_terms_draft.docx`）およびサンプル正本 Excel（`sample_property_master.xlsx`）の生成スクリプト作成（再現性のため Python スクリプトで決定的に生成・コミット）。
- Phase 7A / 7B / 7C ごとの PR 分割（各 Phase を 1 PR として `rubber-duck` 監査 → CI → 本番デプロイ → Playwright 実ブラウザ E2E 検証）。

---

## 8. 設計上の意思決定ログ（現時点の前提）

| 項目 | 決定事項（本設計書の提案） |
|---|---|
| 重点業界 #1 / #2 | **#1 不動産広告審査（既定パック）**、**#2 法令・規程・約款**。他 5 業界は「業種テンプレート」として整理・誤検知修正 |
| 旅行 4IQ パイプラインの配置 | 削除せず独立エントリ **`/?mode=showcase`**（`?mode=pipeline` 互換維持）へ分離。日常画面 `/` にはタブを出さない |
| 営業・SE 管理ツールの配置 | **`/?admin=1`**（`?presenter=1` / `?demo=1` 互換維持）へ分離。日常画面 `/` には「商談・管理」ボタンを出さない |
| Layer 2 LLM の既定状態 | **既定 ON**（Foundry 接続時）。未接続時は自動フォールバックし、AI 候補は必ず `requires_evidence=True` で一括採用不可 |
| 2 人承認の認証方針 | Entra ID 作成案件では **閲覧・決裁とも同一テナント Entra 認証必須＋自己承認を常に禁止**。既存 `/approve` は `WORKBENCH_REQUIRE_DUAL_APPROVAL=true` で禁止、既定 `false` 時のみ例外メニュー扱い。匿名デモは別名入力＋`reviewer_link_demo` 明記 |
| 提出版の同一性保証 | **承認確定時点で生成・不変保存したクリーン提出版バイナリ**（原本書式維持版または修正後テキスト）の SHA-256 を基準とし、Word 変更履歴 `.docx` はレビュー確認用と明確分離 |
| 組織共有 Pack の境界 | `org-` プレフィックス必須で個人 Pack と衝突不可。**Entra 認証済みユーザー限定**で配信し、匿名アクセスへ社内規程を露出させない |
