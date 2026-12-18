"""テスト共通の材料。

ネットワーク・git・Slack APIは呼ばない。対象は純粋関数だけ（Spec「テスト方針」）。
"""

from __future__ import annotations

import pytest

from src.models import Article, Reactions, Story


def make_article(**kwargs) -> Article:
    base = dict(id="", url="https://example.invalid/a", title="見出し",
                source="src", category="ai",
                published_at="2026-09-01T09:00:00+09:00")
    base.update(kwargs)
    return Article(**base)


def make_story(**kwargs) -> Story:
    base = dict(id="s_000001", title="話題", category="ai", keywords=[],
                article_ids=["a1"], first_seen="2026-09-01",
                last_updated="2026-09-01", status="carryover",
                latest_url="https://example.invalid/a")
    base.update(kwargs)
    return Story(**base)


@pytest.fixture
def article():
    return make_article


@pytest.fixture
def story():
    return make_story


@pytest.fixture
def reactions():
    return Reactions


@pytest.fixture(autouse=True)
def _list_mode_by_default():
    """試験では、毎朝の動画（`short.enabled`）を既定で止めて読む。

    本番の毎日の成果物は動画（2026-12-18〜）だが、多くの試験は縮退先の従来の一覧と
    記事化の経路を確かめている。動画の経路は、試験の側で
    `cfg.data["short"]["enabled"] = True` にして確かめる（test_pipeline の video=True）。
    """
    import src.config as config_mod

    original = config_mod._load_yaml

    def load_yaml(path):
        data = original(path)
        if getattr(path, "name", "") == "config.yml" and isinstance(data.get("short"), dict):
            data["short"] = {**data["short"], "enabled": False}
        return data

    # 試験の側の monkeypatch.undo() で外れないよう、別の差し替えにしておく
    patch = pytest.MonkeyPatch()
    patch.setattr(config_mod, "_load_yaml", load_yaml)
    yield
    patch.undo()
