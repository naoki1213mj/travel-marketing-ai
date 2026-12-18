# Phase 7B: 実務コア刷新（二層審査・構造化正本突合・2人承認回付）実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 審査ワークベンチを「実務で顧客の実資料を投入してそのまま承認・提出まで回せる基盤」へ引き上げるため、① Word ヘッダー/フッター/脚注/テキストボックス抽出、② 二層審査（決定的＋全文チャンク LLM 既定 ON）、③ Excel/CSV 構造化正本突合、④ 2 人承認回付ワークフロー（職務分掌・回付中ロック・2 稿目再提出・不変承認版 SHA-256 検証）を一気通貫で実装する。

**Architecture:** 既存の `workbench.py` を過度に肥大化させず、正本突合エンジンを `src/workbench_master_reconcile.py`、2 人承認トークンストア/ワークフロー補助を `src/workbench_approval_flow.py` として責務分離する。バイナリ（原本多世代・正本・固定承認版）は既存の `src/workbench_binary_store.py` へスロットキー付きで保管し、Cosmos DB の 2MB 項目上限を厳守する。フロントエンドは `WorkbenchReviewPortalShell`（`?review_case_id=...#reviewer_token=...`）を独立シェルとして追加し、`ReviewWorkbench.tsx` へ二層バッジ・正本添付/行選択・承認回付・2 稿目アップロード・提出版検証を統合する。

**Tech Stack:** Python 3.14 / FastAPI / Pydantic v2 / openpyxl / python-docx / React 19 / TypeScript / Tailwind CSS v4 / pytest / Vitest / Playwright

**Spec:** `docs/superpowers/specs/2026-12-18-workbench-first-principles-redesign.md` (§5 Phase 7B & §6)

## Global Constraints
- 公開リポジトリ規律: 本番ホスト名・テナント ID・サブスクリプション ID・シークレットを一切書かない。
- Cosmos DB 2MB 保護: 正本バイナリ・多世代原本・固定承認版は `workbench_binary_store` に逃がし、案件ドキュメント内 `master_dataset` はヘッダー＋突合済み/候補行メタデータのみ（≤ 50KB）に制限する。
- トークン安全性: `reviewer_token` は 32-byte urlsafe 乱数、DB には SHA-256 ハッシュのみ保存、API 受信は `X-Reviewer-Token` ヘッダー限定（クエリ文字列禁止）、`hmac.compare_digest` 定数時間比較、ワンタイム失効、7 日 TTL。
- 職務分掌: Entra ID 作成案件は閲覧・決裁とも同一テナント Entra 認証必須＋`caller.oid != requested_by_id` を常に強制（HTTP 403 `SELF_APPROVAL_FORBIDDEN`）。
- テスト後方互換: 既存 pytest 1,302 件・Vitest 487 件の契約を壊さず、テストでは必要に応じ `enable_llm_review=False` を許容しつつ既定動作（Foundry 未接続時は自動フォールバック）を保証する。

## Review Focus
1. **Entra 回付案件の匿名閲覧・自己承認の完全遮断**: Entra ID 作成案件のポータル URL を未認証または作成者本人が開いたとき、閲覧（未認証）は 401/403、決裁（本人）は 403 `SELF_APPROVAL_FORBIDDEN` で確実に拒否されること。
2. **回付中（`pending_review`）ロックと取下げ復帰**: 回付中の案件へ採否変更・適用・再審査・非破壊再検査・削除を送るとすべて HTTP 409 `CASE_LOCKED_PENDING_REVIEW` となり、`withdraw-approval` 後にのみ編集再開できること。
3. **不変承認版バイナリの決定的 SHA-256 一致**: 承認後に `export?format=original` で取得したバイナリを `verify-artifact` へ渡すと 100% 一致し、1 バイトでも改変すると不一致と判定されること。
4. **未承諾変更履歴入り 2 稿目 `.docx` の拒否**: `<w:ins>` / `<w:del>` を含む `.docx` を `upload-revision` へ送ると HTTP 400 `UNACCEPTED_TRACK_CHANGES` で拒否され、既存案件の原本・本文を破壊しないこと。
5. **複数物件原稿での正本誤置換防止**: 2 物件を含む原稿で 1 物件のみ正本一致した場合、他物件の価格・徒歩分数を誤って置換候補に出さないこと（セクション限定＋未帰属は `MASTER-SCOPE-AMBIGUOUS` 確認専用）。

---

### Task 1: Backend — Word 拡張抽出（ヘッダー/フッター/脚注/テキストボックス）＋ 二層チャンク全文 LLM 審査（既定 ON）

**Files:**
- Modify: `src/workbench.py`
- Modify: `src/api/workbench.py`
- Test: `tests/test_workbench.py`

**Interfaces:**
- Produces:
  - `MasterCellCitation(BaseModel)`: `filename`, `sheet_name`, `cell_ref`, `record_key`, `field_name`, `expected_value`, `observed_value`
  - `ReviewFinding` 新フィールド: `detection_tier: Literal["deterministic", "master_data", "llm_candidate"] = "deterministic"`, `confidence: Literal["high", "medium", "low"] | None = None`, `master_citation: MasterCellCitation | None = None`
  - `_extract_docx_text(raw: bytes)` が本文に加えて重複除去済みヘッダー (`[ヘッダー]`)・フッター (`[フッター]`)・脚注 (`[脚注]`)・テキストボックス (`[テキストボックス]`) を抽出し、`ReviewCoverageSummary.exclusions` を更新。
  - `_run_foundry_llm_contextual_review(...)`: 150 行/4,500 字・15 行オーバーラップ・最大 20 チャンク・`asyncio.Semaphore(4)`・60 秒全体期限・チャンク別 Prompt Shield・最大 25 件・Layer 1 重複除外・`detection_tier="llm_candidate"`, `requires_evidence=True`。
  - `CreateCaseRequest.enable_llm_review: bool = True`、`upload` 既定 `enable_llm_review: bool = True`、`RunReviewRequest.enable_llm_review: bool = True`（`run_review_for_case` も既定 `True`）。

- [ ] **Step 1: Write failing tests**（Word ヘッダー/フッター/脚注/テキストボックス抽出、長文マルチチャンク分割＋重複統合＋60 秒上限＋一括採用拒否、既定 ON＋Foundry 未接続時の自動フォールバック）
- [ ] **Step 2: Implement Task 1 in `src/workbench.py` and `src/api/workbench.py`**
- [ ] **Step 3: Run targeted tests & Ruff**

---

### Task 2: Backend — 構造化正本突合エンジン（`src/workbench_master_reconcile.py`）＋ 正本アップロード/行選択 API

**Files:**
- Create: `src/workbench_master_reconcile.py`
- Modify: `src/workbench_binary_store.py`（スロットキー `master` / `approved_artifact` / `rev-{n}` サポートと案件削除時の一括削除）
- Modify: `src/workbench.py`（`ReviewCase.master_dataset`, `selected_master_row_index`, 突合統合 & `RE-CALC-*` 重複抑制 & `BYOD-PRICE` 安全化）
- Modify: `src/api/workbench.py`（`upload` の `master_file` 引数、`POST /api/workbench/cases/{case_id}/master-data`、`RunReviewRequest.selected_master_row_index`）
- Create: `tests/test_workbench_master_reconcile.py`

**Interfaces:**
- Produces:
  - `parse_master_table(raw: bytes, filename: str) -> ParsedMasterTable`（`.xlsx` / `.csv`、5MB・2,000 行上限、ZIP bomb 検査、セル座標保持）
  - `reconcile_document_with_master(document: str, master: ParsedMasterTable, *, selected_row_index: int | None = None, today: date | None = None) -> MasterReconcileResult`
  - `MasterDatasetSummary(BaseModel)`（Cosmos 2MB 保護のため 50KB 以内：ファイル名・シート名・列名・行数・一致行プレビュー・候補一覧）

- [ ] **Step 1: Write failing unit & API tests in `tests/test_workbench_master_reconcile.py`**（一意一致での価格/面積/坪/道路距離→徒歩分数/属性/期限切れ検出とセル座標、0 件/複数件曖昧時の誤置換禁止＋手動行選択、複数物件セクション限定、`RE-CALC-*` 優先重複抑制）
- [ ] **Step 2: Implement `src/workbench_master_reconcile.py`, binary store slots, and `workbench.py` / `api/workbench.py` wiring**
- [ ] **Step 3: Run targeted tests & Ruff**

---

### Task 3: Backend — 2 人承認回付ワークフロー（`src/workbench_approval_flow.py`）＋ 不変承認版保存・検証・2 稿目再提出

**Files:**
- Create: `src/workbench_approval_flow.py`
- Modify: `src/workbench_store.py`（`workbench_review_tokens` SQLite テーブル＆Cosmos `__review_token__` O(1) ルックアップ CRUD）
- Modify: `src/workbench.py`（`status` 拡張、`CaseReviewRequest`, `ReviewReturnRecord`, `ApprovalRecord` HMAC & `approved_artifact_sha256`, `pending_review` ロック、`request_case_approval`, `withdraw_case_approval`, `get_case_for_review_portal`, `decide_case_from_review_portal`, `upload_case_revision`, `verify_case_artifact`, `WORKBENCH_REQUIRE_DUAL_APPROVAL`）
- Modify: `src/api/workbench.py`（6 エンドポイント + 承認済み `export?format=original` の固定バイナリ返却）
- Create: `tests/test_workbench_dual_approval.py`

**Interfaces:**
- Produces:
  - `POST /api/workbench/cases/{case_id}/request-approval`
  - `POST /api/workbench/cases/{case_id}/withdraw-approval`
  - `GET /api/workbench/cases/{case_id}/review-portal`（`X-Reviewer-Token` ヘッダー必須）
  - `POST /api/workbench/cases/{case_id}/review-portal/decision`（`approve` / `return`、職務分掌＋承認者側例外確認）
  - `POST /api/workbench/cases/{case_id}/upload-revision`（未承諾変更履歴拒否＋最大 5 世代保持＋自動差分＆再審査）
  - `POST /api/workbench/cases/{case_id}/verify-artifact`（承認版 SHA-256 バイナリ一致検証）

- [ ] **Step 1: Write failing tests in `tests/test_workbench_dual_approval.py`**（トークンハッシュ保存・Cosmos/SQLite ルックアップ・Entra 閲覧認証必須・自己承認 403・回付中ロック 409・取下げ・期限切れ 410・承認者側例外再確認必須・不変承認版ダウンロード＆`verify-artifact` 一致/改変検知・差し戻し→未承諾変更履歴 400→クリーン 2 稿目再提出→再承認、HMAC 署名検証）
- [ ] **Step 2: Implement `src/workbench_approval_flow.py`, `workbench_store.py`, `workbench.py`, `api/workbench.py`**
- [ ] **Step 3: Run full backend pytest suite & Ruff**

---

### Task 4: Frontend — 二層バッジ・正本添付/行選択・2 人承認ポータル（`WorkbenchReviewPortal`）・2 稿目再提出・提出版検証

**Files:**
- Modify: `frontend/src/lib/workbench-client.ts`
- Modify: `frontend/src/lib/app-route.ts`
- Modify: `frontend/src/lib/i18n.ts`
- Modify: `frontend/src/App.tsx`
- Create: `frontend/src/components/WorkbenchReviewPortalShell.tsx`
- Create: `frontend/src/components/WorkbenchReviewPortal.tsx`
- Create: `frontend/src/components/WorkbenchRequestApprovalDialog.tsx`
- Modify: `frontend/src/components/ReviewWorkbench.tsx`
- Create: `frontend/src/components/WorkbenchReviewPortal.test.tsx`
- Modify: `frontend/src/App.test.tsx` & `frontend/src/components/ReviewWorkbench.test.tsx`

**Interfaces:**
- Consumes: Task 1–3 の全 API・レスポンスフィールド（`detection_tier`, `master_citation`, `master_dataset`, `review_request`, `review_decisions`, `approved_artifact_sha256`, ポータル 6 API）。
- Produces:
  - `/?review_case_id=<id>#reviewer_token=<tok>` で単独表示される承認者専用画面 `WorkbenchReviewPortal`（赤入れ・差分・正本引用・カバレッジ開示・例外確認チェックボックス・承認/差し戻し送信）。
  - `ReviewWorkbench.tsx` の二層フィルタ（`すべて` / `確定・正本` / `AI確認候補` / `未対応`）とティアバッジ（`確定` / `正本不一致` / `AI確認候補`）、セル座標チップ、正本 `.xlsx`/`.csv` 添付＆行セレクタ、主承認ボタン「承認者へ回付」（共有リンク表示・コピー・ポータルを開く・取下げ・差し戻しバナー・2 稿目アップロード・提出版検証）、既存単独承認の補助メニュー化、既定二層審査（`enableLlmReview = true`）。

- [ ] **Step 1: Implement client types/functions, routing, portal shell, dialogs, and ReviewWorkbench updates**
- [ ] **Step 2: Write focused Vitest tests (`WorkbenchReviewPortal.test.tsx`, `App.test.tsx`, `ReviewWorkbench.test.tsx`)**
- [ ] **Step 3: Run full `tsc`, Vitest, ESLint, Vite build, Ruff, and pytest**
- [ ] **Step 4: Run GPT-6.3 Astra `rubber-duck` critique -> fix all blocking items -> PR -> CI -> merge -> production Deploy -> live Playwright E2E**
