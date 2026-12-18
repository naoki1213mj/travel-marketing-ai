# Phase 7A: 分離・引き算（Delete & Simplify）実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 既定 URL `/` を純粋な「根拠付き文書審査ワークベンチ」へ一本化し、旅行 4IQ ショーケース（`?mode=showcase`）と SE/管理者ツール（`?admin=1`）を完全分離するとともに、飾り Foundry IQ 照会の撤去・不動産/法令中心の既定パック再編・1 クリックサンプル審査・赤入れ初期表示・2 本出力・業務語統一を完了する。

**Architecture:** バックエンドは Domain Pack 推奨順・階層分類（`pack_tier: "primary" | "template"`）の追加、未使用 Foundry IQ プレフェッチの除去、および原本 `.docx` ダウンロード/プレビュー API との後方互換維持を行う。フロントエンドは `App.tsx` の URL ルーティングを分離し、`ReviewWorkbench.tsx` の日常 UI から営業ボタン・Web IQ トグル・冗長出力・ベンダー用語を削除して赤入れファーストの 1 本道へ簡素化する。

**Tech Stack:** Python 3.14 / FastAPI / Pydantic v2 / React 19 / TypeScript / Tailwind CSS v4 / pytest / Vitest / Playwright

**Spec:** `docs/superpowers/specs/2026-12-18-workbench-first-principles-redesign.md` (§5 Phase 7A)

## Global Constraints
- 公開リポジトリ規律: 本番ホスト名・テナント ID・サブスクリプション ID・シークレットを一切書かない。
- 後方互換: `?mode=pipeline` は `?mode=showcase` のエイリアス、`?presenter=1` / `?demo=1` は `?admin=1` のエイリアスとして動作させ既存ブックマークを壊さない。
- API 後方互換: `/api/workbench/cases` の `enable_web_iq` フィールドや `.pptx` / `.md` エクスポート形式は API 層で維持する（UI 側のみ整理）。
- 旅行 4IQ ショーケース（PR #11/#12）の機能とテストを破壊しない。
- 型ヒントは `str | None` 形式、コメント・docstring は日本語、パッケージ管理は `uv`。

## Review Focus
1. **既存 Cosmos DB 案件・旧 `domain_id`（`proposal_review` 等）の読み込み**: 既定パックを `real_estate` に変更しても、既存案件 `domain_id="proposal_review"` の再読込・再審査・エクスポートがエラーにならず完走すること。
2. **飾り Foundry IQ 照会の完全撤去**: `run_review_for_case` 実行時に `search_knowledge_base_for_kb` が呼ばれず、`evidence_sources` に `source="foundry_iq"` の `used_in_verdict=False` レコードが混入しないこと（AI Search 未構成でも構成済みでも同様）。
3. **日常 `/` 画面からの完全排除**: `?admin=1` や `?mode=showcase` を付けずに `/` を開いたとき、ヘッダーに「企画書をつくる（旅行サンプル）」タブも「商談・管理」ボタンも表示されず、`Web IQ` トグルも表示されないこと。
4. **URL エイリアス互換**: `/?mode=showcase`・`/?mode=pipeline` は旅行 4IQ ショーケース単独で開き、`/?admin=1`・`/?presenter=1`・`/?demo=1` は管理者/SE ツール群が開くこと。
5. **1 クリックサンプル体験の競合安全性**: 「サンプルで体験」連打または別パック切替直後の実行で、古い非同期リクエストが新しいパックの表示を上書きしないこと（既存の `requestGenRef` 世代ガードを適用）。

---

### Task 1: Backend — 既定パック再編（`real_estate` / `legal_regulatory` 優先 & `pack_tier` 追加）と飾り Foundry IQ 照会削除

**Files:**
- Modify: `src/domain_packs/_schema.py`
- Modify: `src/domain_packs/registry.py`
- Modify: `src/api/workbench.py`
- Modify: `src/workbench.py`
- Test: `tests/test_workbench.py`（および `tests/test_domain_packs.py` 等、既存テスト更新）

**Interfaces:**
- Produces:
  - `DomainPack.public_summary()` に `pack_tier: Literal["primary", "template"]`（`real_estate`, `legal_regulatory` が `"primary"`、その他内蔵パックは `"template"`）を含める。
  - `GET /api/domains` の `default_domain_id` が `"real_estate"` になり、`domains` 配列が `real_estate`, `legal_regulatory` を先頭にした推奨順で返る。
  - `run_review_for_case` は `_prefetch_foundry_iq_for_pack` を呼び出さず、`evidence_sources` に `source == "foundry_iq"`（`used_in_verdict=False`）を含めない。

- [ ] **Step 1: Write failing tests**
  - `list_domain_packs()[0].id == "real_estate"` および `[p.id for p in list_domain_packs()[:2]] == ["real_estate", "legal_regulatory"]`。
  - `GET /api/domains` の `default_domain_id == "real_estate"`、かつ各パックに `pack_tier`（`real_estate`/`legal_regulatory` は `"primary"`、`proposal_review` 等は `"template"`）が含まれること。
  - `run_review_for_case` 実行時に `search_knowledge_base_for_kb` が 1 回も呼ばれず、`evidence_sources` に `source == "foundry_iq"` が含まれないこと。
  - 既存の `domain_id="proposal_review"` 案件が引き続き作成・審査・エクスポートできること（後方互換）。
- [ ] **Step 2: Run tests to verify failure**
  - Run: `uv run pytest tests/test_workbench.py -k "default_domain or foundry_iq or pack_tier" -q`
- [ ] **Step 3: Implement backend changes**
  - `src/domain_packs/registry.py`: `_PREFERRED_ORDER` を `("real_estate", "legal_regulatory", "retail_cpg", "manufacturing", "insurance_fin", "travel", "proposal_review")` に変更し、`PRIMARY_DOMAIN_PACK_IDS = frozenset({"real_estate", "legal_regulatory"})` を公開。
  - `src/domain_packs/_schema.py`: `public_summary()` に `"pack_tier": "primary" if self.id in {"real_estate", "legal_regulatory"} else "template"` を含める（カスタム Pack は `api/workbench.py` で `"custom"` または `is_custom=True` と併用）。
  - `src/api/workbench.py`: `default_domain_id` フォールバックを `"real_estate"` に更新。
  - `src/workbench.py`: `run_review_for_case` から `_prefetch_foundry_iq_for_pack` 呼び出しを削除し、未使用の `_prefetch_foundry_iq_for_pack` を削除（または明示的に参照箇所ゼロを確認して除去）。既存テストで `foundry_iq` モックに依存している箇所を新契約へ更新。
- [ ] **Step 4: Verify backend tests & Ruff**
  - Run: `uv run ruff check src tests && uv run pytest tests/test_workbench*.py tests/test_domain_packs.py tests/test_pack_studio*.py -q`
- [ ] **Step 5: Commit**

---

### Task 2: Frontend — URL 完全分離（`/` 日常審査 vs `?admin=1` 管理・SE vs `?mode=showcase` 旅行 4IQ）と業務語統一

**Files:**
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/lib/i18n.ts`
- Modify: `frontend/src/lib/workbench-client.ts`
- Modify: `frontend/src/components/SalesDemoGuideModal.tsx`
- Modify: `frontend/src/App.test.tsx`
- Modify: `frontend/src/components/SalesDemoGuideModal.test.tsx`

**Interfaces:**
- Consumes: `GET /api/domains` の `default_domain_id` (`"real_estate"`) と `pack_tier` (`"primary" | "template"`).
- Produces:
  - `App.tsx`:
    - `appMode`: `?mode=showcase` または `?mode=pipeline` のときだけ `'pipeline'`（旅行 4IQ ショーケース単独表示、審査タブなし）。それ以外は常に `'workbench'`（日常審査ワークベンチ単独表示、旅行タブなし）。
    - `adminMode`（旧 `presenterMode`）: `?admin=1` / `?presenter=1` / `?demo=1` のときだけ `true`。日常 `/` のヘッダーには「商談・管理」ボタンを**描画しない**（`adminMode === true` のときのみ「管理モード終了」または管理バッジを表示）。
    - クロスアプリ引き継ぎ（`handoffDocument` / `handleHandoffToWorkbench`）を `App.tsx` から削除し、2 アプリの境界を完全に切る。
  - `SalesDemoGuideModal.tsx`: 共有 URL の生成をクリーン業務 URL（`/?domain=<id>`）と管理者/SE URL（`/?domain=<id>&admin=1`）に統一し、旅行 4IQ ショーケースへの独立リンク（`/?mode=showcase`）を案内欄に明記。
  - `i18n.ts`: 日常 UI タイトルを「根拠付き文書審査ワークベンチ」、ベンダー用語（「Pack ルール」→「審査基準」、「局所反映」→「修正を反映」、「rev.N」→「第 N 版」等）を ja/en/zh で統一。

- [ ] **Step 1: Write/update failing frontend tests in `App.test.tsx` and `SalesDemoGuideModal.test.tsx`**
  - `/` 既定起動時: 審査ワークベンチのみ表示され、「企画書をつくる（旅行サンプル）」タブと「商談・管理」ボタンが存在しないこと。
  - `/?mode=showcase` および `/?mode=pipeline`: 旅行 4IQ ショーケースが単独表示され、審査タブが表示されないこと。
  - `/?admin=1` / `/?presenter=1` / `/?demo=1`: `ReviewWorkbench` に `presenterMode={true}` が渡されること。
- [ ] **Step 2: Run tests to confirm failures**
  - Run: `cd frontend && npm run test -- src/App.test.tsx src/components/SalesDemoGuideModal.test.tsx`
- [ ] **Step 3: Implement `App.tsx`, `i18n.ts`, `workbench-client.ts`, `SalesDemoGuideModal.tsx`**
- [ ] **Step 4: Verify frontend tests**
  - Run: `cd frontend && npm run test -- src/App.test.tsx src/components/SalesDemoGuideModal.test.tsx`
- [ ] **Step 5: Commit**

---

### Task 3: Frontend — `ReviewWorkbench.tsx` の引き算（Web IQ トグル削除・赤入れ初期表示・1 クリックサンプル審査・2 グループパック選択・2 本主出力）

**Files:**
- Modify: `frontend/src/components/ReviewWorkbench.tsx`
- Modify: `frontend/src/components/WorkbenchDomainTabs.tsx`
- Modify: `frontend/src/components/ReviewWorkbench.test.tsx`

**Interfaces:**
- Consumes: `DomainPackSummary.pack_tier`, `presenterMode`（`?admin=1` 時のみ `true`）。
- Produces:
  - 日常 `/` のパック選択 `<select>` を `<optgroup label="重点パック（実務対応）">`（`real_estate`, `legal_regulatory`）と `<optgroup label="業種テンプレート（参考）">`（その他 5 パック）および `<optgroup label="カスタム基準">` に整理し、初期選択を `real_estate` に統一。
  - 「サンプルで体験」クリック時、テキスト挿入だけでなく即座に `createWorkbenchCase(..., auto_review: true)` を実行し（`requestGenRef` 世代ガード付き）、完了直後に **赤入れビュー（`docTab = 'visual'`）** を表示する。通常の審査・アップロード・再審査完了後も `docTab = 'visual'` を初期表示にする（差分比較時は従来通り `diff` へ切替可）。
  - 日常 UI および管理ドロワーから Web IQ トグル（`enableWebIq`）とデータ越境バナーを完全削除（送信値も常に `enable_web_iq: false`）。
  - 主出力ボタンを **「Word で出力（変更履歴付き）」** と **「Excel 指摘対応表」** の 2 つに整理（原本 Office あり案件のクリーン原本や `.pptx`/`.md` は「その他の形式 ▾」へ格納）。
  - 制作パイプラインからの引き継ぎ（`handoffDocument` / `onHandoffConsumed`）関連コードを削除。

- [ ] **Step 1: Write/update failing tests in `ReviewWorkbench.test.tsx`**
  - 初期ロードで `real_estate` が既定選択され、重点パック / 業種テンプレートのグループ分けが描画されること。
  - 「サンプルで体験」1 クリックで `createWorkbenchCase` が呼ばれ、審査完了直後に赤入れビュー（`visual`）がアクティブになること。
  - Web IQ トグルが日常モードにも管理モードにも表示されないこと。
  - 主出力ボタンが「Word 変更履歴」「Excel 対応表」の 2 本になり、その他形式が折りたたみメニューに収まること。
- [ ] **Step 2: Run tests to confirm failures**
  - Run: `cd frontend && npm run test -- src/components/ReviewWorkbench.test.tsx`
- [ ] **Step 3: Implement `ReviewWorkbench.tsx` and `WorkbenchDomainTabs.tsx`**
- [ ] **Step 4: Run full frontend & backend test suites + typecheck + lint + build**
  - Run:
    - `uv run ruff check src tests && uv run pytest tests/test_workbench*.py tests/test_domain_packs.py tests/test_pack_studio*.py tests/test_egov_law_client.py -q`
    - `cd frontend && npx tsc --noEmit && npm run test && npm run lint && npm run build`
- [ ] **Step 5: Commit & run GPT-6.3 Astra `rubber-duck` review**
