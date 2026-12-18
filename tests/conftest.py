"""テスト全体の共通設定。"""

from __future__ import annotations

import pytest

import src.config as config_module


@pytest.fixture(autouse=True)
def _isolate_foundry_project_endpoint(monkeypatch) -> None:
    """開発者端末の azd env / .env にある Foundry 接続先をテストから参照しない。

    審査ワークベンチの AI 確認候補（Layer 2）は既定 ON のため、接続先が残っていると単体テストが実際の
    Foundry へ原稿を送信してしまう。接続先が必要なテストは個別に `monkeypatch.setenv` で設定する。
    """
    monkeypatch.setattr(config_module, "_get_azd_env_values", lambda: {})
    monkeypatch.delenv("AZURE_AI_PROJECT_ENDPOINT", raising=False)
    monkeypatch.delenv("FOUNDRY_PROJECT_ENDPOINT", raising=False)
