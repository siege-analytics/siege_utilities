# STRONG control: pins the value at and around the boundary, so comparison /
# branch / return mutants of target.classify are caught (reported KILLED).
from target import classify


def test_classify_values():
    assert classify(-5) == "neg"
    assert classify(0) == "pos"
    assert classify(7) == "pos"
