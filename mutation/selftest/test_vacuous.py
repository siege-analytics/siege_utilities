# VACUOUS control: exercises target.classify but asserts only presence, never
# value — the pro-forma shape mutation testing exists to expose. Every mutant
# must SURVIVE this test, or the engine is not actually checking behaviour.
from target import classify


def test_classify_runs():
    assert classify(-5) is not None
    assert classify(0) is not None
    assert classify(7) is not None
