"""Real coverage for ``py_round`` (#2520).

``siege_utilities.distributed.spark_utils.py_round`` exists to preserve the
Python builtin ``round`` before the module's ``from pyspark.sql.functions
import *`` wildcard shadows the name ``round`` with PySpark's column function.
The contract is: ``py_round`` keeps builtin rounding semantics regardless of
whether PySpark is installed. Flagged uncovered by the symbol-coverage scanner.
"""
import builtins

from siege_utilities.distributed.spark_utils import py_round


def test_py_round_is_the_builtin_round():
    assert py_round is builtins.round


def test_py_round_keeps_builtin_bankers_rounding():
    # builtin round uses banker's rounding (round-half-to-even).
    assert py_round(0.5) == 0
    assert py_round(1.5) == 2
    assert py_round(2.5) == 2


def test_py_round_honours_ndigits():
    assert py_round(3.14159, 2) == 3.14
    assert py_round(2.675, 2) == 2.67  # float-repr quirk, same as builtin
