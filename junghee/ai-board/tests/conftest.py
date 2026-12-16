import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["LLM_MODE"] = "offline"  # 테스트는 API 비용 없이 (.env에 키가 있어도)

from board import create_services  # noqa: E402


@pytest.fixture(scope="session")
def e5_services(tmp_path_factory):
    """실제 embedding 모델(e5)로 만든 서비스. RAG 검색 품질 테스트용."""
    return create_services(db_path=str(tmp_path_factory.mktemp("e5") / "board.db"), embedder="sentence")


@pytest.fixture()
def fast_services(tmp_path):
    """해싱 embedding으로 만든 가벼운 서비스. API·tool·Agent 로직 테스트용."""
    return create_services(db_path=str(tmp_path / "board.db"), embedder="hash")
