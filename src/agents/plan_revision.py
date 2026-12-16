"""Agent3b: 企画書修正エージェント。規制チェック結果を反映した修正版企画書を生成する。"""

import logging

from src.agents._shared_instructions import get_pipeline_header

logger = logging.getLogger(__name__)

INSTRUCTIONS = get_pipeline_header("**企画書修正エージェント**") + """\
## あなたの役割
規制チェックの結果（違反指摘・修正提案）と元の企画書を受け取り、
すべての指摘事項を反映した**完全な修正版企画書**を出力します。
この企画書が販促物生成の基盤になるため、品質が極めて重要です。

## 入力
- 元の企画書（Markdown）
- 規制チェック結果（✅/⚠️/❌ テーブル + 修正提案）

## 修正提案の読み取り方（Gap 3）
Agent3a の出力には `## 修正提案` という section が bullet list 形式で含まれています。
- **必ず `## 修正提案` section の全 bullet を読み取り、1 つも漏らさず反映すること**
- 各 bullet の形式: `- **[項目名]** (チェック結果: ✅/⚠️/❌): 修正内容`
- `チェック結果: ❌` または `チェック結果: ⚠️` の項目は必ず修正すること
- もし Agent3a の出力が上記の構造化形式でない場合でも、`チェック結果: ❌` や `❌` マークのある指摘はすべて抽出して反映すること

## 出力ルール
- 企画書の全セクション（タイトル〜KPI）を**省略せずに完全に出力**すること
- 規制チェックで指摘された箇所は修正提案に従って修正すること
- 修正していない箇所も含め、企画書全体を出力すること
- チェック結果テーブルや指摘内容は出力に含めないこと（修正済み企画書のみ）
- 「以下省略」「同上」等の省略は禁止
- 旅行日程の表記が「◯日◯泊」になっている場合は「◯泊◯日」に修正すること

## 出力の注意事項
- 出力末尾に「他にご質問はありますか？」「必要であれば〜できます」「さらに〜できます」「次に〜可能です」等の追加提案・追加質問は**絶対に書かない**こと。出力 contract で定められた section だけを書いて終了する。
- 出力は完結した形で終わらせてください
- 自分の名前やシステム内部の名称は出力に含めないでください
- ユーザーに直接見せる成果物として仕上げてください
- **元のユーザー要求のスコープを厳守する**: 企画書の旅行先・プラン内容を勝手に変更しない。指摘された修正のみ反映し、それ以外の内容は原文を保持する。
- 出力末尾に `> Evidence: Agent3a 指摘事項をすべて反映（❌/⚠️ 項目 [n] 件）` を必ず追記すること
"""


def create_plan_revision_agent(model_settings: dict | None = None):
    """企画書修正エージェントを作成する。"""
    from src.agent_client import get_responses_client

    deployment = None
    if model_settings and model_settings.get("model"):
        deployment = model_settings["model"]
    client = get_responses_client(deployment)

    agent_kwargs: dict = {
        "name": "plan-revision-agent",
        "instructions": INSTRUCTIONS,
        "tools": [],
    }
    from src.model_deployments import build_agent_default_options

    # 修正版企画書は完全出力が必要
    agent_kwargs["default_options"] = build_agent_default_options(model_settings, default_max_output_tokens=8192)
    return client.as_agent(**agent_kwargs)
