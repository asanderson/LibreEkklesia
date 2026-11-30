"""A deliberately failing test: proves that a failing check blocks merging (P0-10, #11).

This branch and its pull request are closed without merging.
"""


def test_planted_failure() -> None:
    assert 1 + 1 == 3, "planted failure"
