"""Tiny self-test target for harness-honesty controls (see selftest.sh)."""


def classify(n):
    """Return 'neg' for n < 0, else 'pos'."""
    if n < 0:
        return "neg"
    return "pos"
