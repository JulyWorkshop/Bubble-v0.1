import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import universe as u


@pytest.mark.parametrize(
    "code,board",
    [
        ("sh600000", "main"), ("sh601318", "main"), ("sh603000", "main"),
        ("sh605000", "main"), ("sz000001", "main"), ("sz001234", "main"),
        ("sz002415", "main"), ("sz003000", "main"), ("sz300750", "chinext"),
        ("sz301000", "chinext"), ("sh688981", "star"), ("sh689009", "star"),
        ("bj830799", "bse"), ("bj920001", "bse"), ("sh510300", "other"),
        ("sz159915", "other"),
    ],
)
def test_classify_board(code, board):
    assert u.classify_board(code) == board


def test_eligible_default_main_board_only():
    boards = frozenset({"main"})
    assert u.eligible("sh600000", "浦发银行", boards)
    assert u.eligible("sz000001", "*ST平安", boards)  # ST 保留
    assert u.eligible("sz001234", "新股", boards)  # 新股保留
    assert not u.eligible("sz300750", "宁德时代", boards)
    assert not u.eligible("sh688981", "中芯国际", boards)
    assert not u.eligible("sh510300", "沪深300ETF", boards)
    assert u.eligible("sz300750", "宁德时代", frozenset({"main", "chinext"}))


def test_normalize_code_and_unknown():
    assert u.normalize_code("600000") == "sh600000"
    assert u.normalize_code("000001") == "sz000001"
    assert u.normalize_code("300750") == "sz300750"
    assert u.normalize_code("688981") == "sh688981"
    with pytest.raises(ValueError):
        u.normalize_code("abc")
    assert u.classify_board("sz999999") == "other"


def test_default_boards_and_validation():
    assert u.DEFAULT_BOARDS == frozenset({"main"})
    with pytest.raises(ValueError):
        u.validate_boards({"main", "nope"})
    assert u.validate_boards({"main", "chinext"}) == frozenset({"main", "chinext"})
    assert "bse" not in u.AUTO_BOARDS
