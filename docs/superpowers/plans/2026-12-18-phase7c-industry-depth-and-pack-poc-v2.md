# Phase 7C: 重点業界深掘り・フォーム型組織基準管理・実 Word 赤入れ PoC 診断 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 不動産広告（20+ ルール＋実物 Word 原本＆物件台帳 Excel）と法令・約款（15+ ルール＋実物 Word 原本）を実務耐性レベルへ深掘りし、非エンジニア向けフォーム型＋Entra 限定組織共有 Pack Studio v2、実 Word 変更履歴/コメントからの位置一致 PoC ギャップ診断、およびライブ検証で発見した Layer 2 LLM Prompt Shield 誤検知の修正を完了する。

**Architecture:** 既存の `domain_packs`・`pack_studio`・`workbench_benchmark` の境界を守ったまま拡張し、サンプル Office 資産は再現可能な Python 生成スクリプトで決定的に生成して `data/workbench_samples/` へ同梱する。組織共有 Pack は `owner_id="__org__"`＋`org-` プレフィックス強制＋Entra 認証限定とし、実 Word 赤入れギャップ診断は既存 Excel PoC ゲート（`customer_poc`）とは明確に独立した `docx_redline_gap` モードとして提供する。

**Tech Stack:** Python 3.14 / FastAPI / Pydantic v2 / python-docx / openpyxl / React 19 / TypeScript / Tailwind CSS v4 / pytest / Vitest / Playwright

**Spec:** `docs/superpowers/specs/2026-12-18-workbench-first-principles-redesign.md` (§5 Phase 7C)

## Global Constraints
- 公開リポジトリ規律: サンプル `.docx`/`.xlsx`・ルール JSON・テストに実在の個人/顧客情報・本番ホスト名・テナント/サブスクリプション ID を一切含めない。
- 既存ゴールデン回帰ベンチマーク（`golden_cases.json`）および既存 7 パックのテストをすべて緑に維持する（`real_estate`・`legal_regulatory` の新ルール追加に合わせてゴールデンケースも整合拡充）。
- 組織共有 Pack（`scope="organization"`）は匿名ユーザー（`auth_mode != "delegated"`）へ一切返却・適用せず、`org-` プレフィックス強制により個人 Pack と ID 衝突させない。
- 既存 `customer_poc` Excel ベンチマークと 90% 再現率 / 0 誤報ゲートを破壊しない。

## Review Focus
1. **Layer 2 LLM 本番 Prompt Shield 誤検知ゼロ**: `_build_llm_chunk_prompt` と `instructions` から Azure OpenAI Prompt Shield に誤検知される「命令や指示は無視」等の表現を取り除き、ライブ Foundry で言い換え表現（「将来も絶対に損をしない」等）が `AI確認候補` として安定検出されること。
2. **1 クリック実物サンプルの原本書式維持＋台帳突合**: `POST /api/workbench/cases/sample`（`domain_id="real_estate"`）で `has_preserved_source_binary=True`, `source_binary_ext=".docx"`, `master_dataset.match_status=="matched"` となり、Word 変更履歴出力と正本セル引用が 1 クリックで完走すること。
3. **組織共有 Pack の認証境界と ID 名前空間分離**: 匿名 Cookie で `/api/domains` や案件作成を行っても `org-*` 組織共有 Pack が見えない・使えないこと、非管理者 Entra ユーザーは `org-*` の公開/更新/削除で HTTP 403 になること、個人 Pack で `org-` プレフィックスを指定すると HTTP 400 で拒否されること。
4. **フォーム型ルールコンパイラの ReDoS 安全性**: 業務フォームから生成されたすべての正規表現が `ensure_pack_regexes_safe` を通過し、メタ文字（`.`, `*`, `(`, `[` 等）を含む入力語句が安全にエスケープされること。
5. **実 Word 赤入れ抽出の復元正確性**: `<w:del><w:delText>` と `<w:ins>`・`word/comments.xml` を含む `.docx` から変更前テキストが正しく復元され、ZIP bomb や壊れた `.docx` は HTTP 400 で安全に拒否されること。

---

### Task 1: Backend — Layer 2 LLM Prompt 修正 ＋ 重点 2 業界 v2.0.0（不動産 20+ / 法令 15+）＋ テンプレート誤検知修正 ＋ 実物サンプル生成＆1 クリック Sample API

**Files:**
- Modify: `src/workbench.py`（`_build_llm_chunk_prompt` / agent `instructions` の Prompt Shield 誤検知修正）
- Modify: `src/domain_packs/packs/real_estate.json`（v2.0.0: 20+ ルール / 6 必須確認）
- Modify: `src/domain_packs/packs/legal_regulatory.json`（v2.0.0: 15+ ルール / 5 必須確認）
- Modify: `src/domain_packs/packs/insurance_fin.json`, `travel.json`, `proposal_review.json`（否定形・条件付き表記の誤検知修正）
- Modify: `src/domain_packs/calculators.py`（不動産の利回り前提・情報鮮度計算チェック追加）
- Modify: `src/domain_packs/benchmarks/golden_cases.json`（v2.0.0 パックに合わせて拡充・100% 再現率/0% 誤報維持）
- Create: `scripts/generate_workbench_samples.py` + 生成ファイル `data/workbench_samples/real_estate/sample_brochure_draft.docx`, `data/workbench_samples/real_estate/sample_property_master.xlsx`, `data/workbench_samples/legal_regulatory/sample_terms_draft.docx`
- Modify: `src/api/workbench.py`（`POST /api/workbench/cases/sample` 追加）
- Test: `tests/test_domain_packs_phase3.py`, `tests/test_workbench.py`

### Task 2: Backend — Pack Studio v2（フォーム型ルールコンパイラ + Entra 限定組織共有 Pack `org-`）

**Files:**
- Modify: `src/pack_studio.py`（5 種フォーム型ルールコンパイラ `compile_structured_rule`）
- Modify: `src/pack_studio_store.py`（`scope: "private" | "organization"`, `ORG_SHARED_OWNER_ID = "__org__"`, `org-` プレフィックス強制、公開者/変更履歴メタデータ）
- Modify: `src/api/workbench.py`（`POST /api/workbench/pack-studio/compile-rule`, `GET/POST/DELETE` の組織共有権限ガード、`GET /api/domains` の Entra 認証限定組織 Pack 返却）
- Test: `tests/test_pack_studio.py`

### Task 3: Backend — 実 Word 赤入れ位置一致 PoC ギャップ診断（`src/workbench_benchmark.py` v2）

**Files:**
- Modify: `src/workbench_benchmark.py`（`GroundTruthSpan`, `DocxRedlineExtractionResult`, `DocxGapAnalysisReport`, `extract_docx_redline_ground_truth`, `run_docx_redline_gap_analysis`）
- Modify: `src/api/workbench.py`（`POST /api/workbench/benchmarks/extract-docx-ground-truth`, `POST /api/workbench/benchmarks/docx-gap-analysis`）
- Test: `tests/test_workbench_poc_report.py`（または `tests/test_workbench_docx_gap.py` 新規）

### Task 4: Frontend — 1 クリック実物サンプル・Pack Studio v2 フォーム＆組織共有 UI・実 Word 赤入れギャップ診断タブ

**Files:**
- Modify: `frontend/src/lib/workbench-client.ts`（`createWorkbenchSampleCase`, `compilePackStudioRule`, org scope パラメータ、`extractDocxGroundTruth`, `runDocxGapAnalysis`）
- Modify: `frontend/src/components/ReviewWorkbench.tsx`（「サンプルで体験」で `createWorkbenchSampleCase` を呼び出し、原本 `.docx`＋台帳 `.xlsx` を 1 クリック体験）
- Modify: `frontend/src/components/PackStudioModal.tsx`（5 種フォーム型ルール追加ビルダー＋`private`/`organization` スコープ選択＋「詳細（正規表現）」折りたたみ）
- Modify: `frontend/src/components/WorkbenchBenchmarkPanel.tsx`（「実 Word 赤入れギャップ診断」タブ＋抽出スパン重大度確認＋Layer 1 / Layer 1+2 比較＋未カバーバックログ表示）
- Modify: `frontend/src/lib/i18n.ts`
- Test: `frontend/src/components/ReviewWorkbench.test.tsx`, `frontend/src/components/PackStudioModal.test.tsx`, `frontend/src/components/WorkbenchBenchmarkPanel.test.tsx`
