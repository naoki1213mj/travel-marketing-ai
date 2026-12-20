"""テスト全体の共通設定。"""

from __future__ import annotations

import pytest

import src.config as config_module


@pytest.fixture(autouse=True)
def _isolate_foundry_project_endpoint(monkeypatch) -> None:
    """開発者端末の azd env / .env にある Foundry 接続先をテストから参照しない。

    審査ワークベンチの AI 確認候補（Layer 2）は既定 ON のため、接続先が残っていると単体テストが実際の
    Foundry へ原稿を送信してしまう。4IQ の Foundry IQ（Azure AI Search）・Content Understanding OCR・
    Fabric IQ のライブ正本も同様に、端末の接続先で実サービスへ照会しないよう除外する。
    接続先が必要なテストは個別に `monkeypatch.setenv` で設定する。
    """
    monkeypatch.setattr(config_module, "_get_azd_env_values", lambda: {})
    for name in (
        "AZURE_AI_PROJECT_ENDPOINT",
        "FOUNDRY_PROJECT_ENDPOINT",
        "SEARCH_ENDPOINT",
        "AZURE_SEARCH_ENDPOINT",
        "SEARCH_API_KEY",
        "AZURE_SEARCH_API_KEY",
        "CONTENT_UNDERSTANDING_ENDPOINT",
        "WORKBENCH_FABRIC_MASTER_TABLE",
        "WORKBENCH_FABRIC_MASTER_DETAIL_TABLES",
    ):
        monkeypatch.delenv(name, raising=False)
