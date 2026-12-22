"""R-1846 source-level lint aid over the four CRM connectors (#1846).

NON-EXHAUSTIVE and NOT a closure proof. The guarantee that no configured
credential leaves a public connector method is the RUNTIME boundary
(``_SecretRedactionMixin``'s public-method exception wrap and
``RedactingLogger``'s final-record sanitization), exercised by
``test_1846_r4_runtime_sinks.py`` and ``test_1846_r5_boundary_allmethods.py``
against actual emitted text. An adversarial review (#1846 R-1846-5) measured
this AST classifier at 35 false-negatives over 46 synthetic programs: it trusts
attribute/receiver/bare-name spellings without provenance, sees only JoinedStr
forms and positional args, does not follow aliases, `%`/`.format`/concatenation,
raise causes, helper modules, or logging ``extra``/``exc_info``. Keep it only as
a cheap source-level nudge that new ``raise``/log sites prefer a redactor call
or a literal template; a pass here proves nothing about runtime safety. The
source is parsed, never imported, so it runs without the optional transport
dependencies (requests, msal, duckdb).
"""
import ast
from pathlib import Path

import pytest

CONNECTOR_DIR = Path(__file__).resolve().parents[1] / "siege_utilities" / "connectors"
CONNECTORS = ["salesforce.py", "hubspot.py", "zoho.py", "dynamics.py"]

# Calls whose result is already value-redacted / short-credential-suppressed.
# ``_redact`` (key+value redaction, no truncation) and the module-level
# ``redact_secrets`` were added for the data-side connectors (#2296): a
# ``raise ... from e`` that wants to keep the driver detail routes it through
# one of these so a configured credential cannot survive in the message.
REDACTORS = {"_redact_field", "_safe_upstream_detail", "_extract_error", "_redact"}
# Bare-name redactor calls (not attribute calls) treated as safe: the
# connector-neutral key+value redaction primitive, used at module-level raise
# sites that have no ``self`` to carry the funnel (#2296).
NAME_REDACTORS = {"redact_secrets"}
# Bare names that are reviewed non-credential diagnostics: the HTTP verb,
# integer counters, an integer HTTP status code, and the Zoho data-center enum
# that a config ValueError echoes back to the caller (it is validated against a
# fixed set and carries no credential). A caller object/entity type is NOT on
# this list -- it reaches the check as a bare parameter and fails until wrapped.
SAFE_BARE_NAMES = {
    "method", "attempt", "attempts", "total", "processed", "failed",
    "elapsed", "succeeded", "count", "status", "data_center",
}
# Attribute leaves that are trusted: exception/type names, HTTP status ints,
# and the Salesforce Bulk timeout (a reviewed-safe numeric duration, never a
# credential; interpolated into the timeout message so the duration stays
# visible, #1438).
SAFE_ATTRS = {"__name__", "status_code", "_bulk_timeout"}
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical"}


def _assignments(func):
    """Map name -> RHS expressions assigned in this function's own body."""
    out = {}

    def visit(nodes):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue  # a nested scope cannot bind this function's names
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        out.setdefault(target.id, []).append(node.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                out.setdefault(node.target.id, []).append(node.value)
            elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
                out.setdefault(node.target.id, []).append(node.value)
            visit(list(ast.iter_child_nodes(node)))

    visit(list(func.body))
    return out


def _is_safe(node, assigns, seen):
    """A value interpolated into an exception message is reviewed-safe."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.JoinedStr):
        return all(
            _is_safe(part.value, assigns, seen)
            for part in node.values
            if isinstance(part, ast.FormattedValue)
        )
    if isinstance(node, ast.FormattedValue):
        return _is_safe(node.value, assigns, seen)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _is_safe(node.left, assigns, seen) and _is_safe(node.right, assigns, seen)
    if isinstance(node, ast.IfExp):
        return _is_safe(node.body, assigns, seen) and _is_safe(node.orelse, assigns, seen)
    if isinstance(node, ast.Attribute):
        return node.attr in SAFE_ATTRS
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            # A bare-name redactor call (redact_secrets(...)) fully redacts its
            # argument, so the interpolated result is safe regardless of args.
            return node.func.id in NAME_REDACTORS
        if not isinstance(node.func, ast.Attribute):
            return False
        if node.func.attr in REDACTORS:
            return True
        # A method on a trusted receiver with trusted arguments, e.g.
        # ", ".join(ZOHO_DATA_CENTERS.keys()). An upstream receiver (self._raw(),
        # job_info.get(...)) is not safe because the receiver is not safe.
        return (
            _is_safe(node.func.value, assigns, seen)
            and all(_is_safe(arg, assigns, seen) for arg in node.args)
            and all(_is_safe(kw.value, assigns, seen) for kw in node.keywords)
        )
    if isinstance(node, ast.Name):
        if node.id.isupper() or node.id in SAFE_BARE_NAMES:
            return True
        if node.id in assigns and node.id not in seen:
            return all(_is_safe(rhs, assigns, seen | {node.id}) for rhs in assigns[node.id])
        return False
    return False


def _message_strings(node, assigns, seen, acc):
    """Collect JoinedStr nodes reachable as the exception/error message."""
    if node is None:
        return
    if isinstance(node, ast.JoinedStr):
        acc.append(node)
        return
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        _message_strings(node.left, assigns, seen, acc)
        _message_strings(node.right, assigns, seen, acc)
        return
    if isinstance(node, ast.IfExp):
        _message_strings(node.body, assigns, seen, acc)
        _message_strings(node.orelse, assigns, seen, acc)
        return
    if isinstance(node, ast.Call):
        for arg in node.args:
            _message_strings(arg, assigns, seen, acc)
        return
    if isinstance(node, ast.Name) and node.id in assigns and node.id not in seen:
        for rhs in assigns[node.id]:
            _message_strings(rhs, assigns, seen | {node.id}, acc)


def _is_log_call(node):
    func = node.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr in LOG_METHODS
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == "_log"
    )


def violations(source, label):
    """Return a list of contract violations in one connector source string."""
    tree = ast.parse(source)
    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }

    def enclosing_func(node):
        cur = node
        while cur in parents:
            cur = parents[cur]
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return cur
        return None

    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise):
            func = enclosing_func(node)
            assigns = _assignments(func) if func else {}
            acc = []
            _message_strings(node.exc, assigns, set(), acc)
            for joined in acc:
                for part in joined.values:
                    if isinstance(part, ast.FormattedValue) and not _is_safe(part.value, assigns, set()):
                        found.append(
                            f"{label}:{part.value.lineno} raise interpolates "
                            f"unredacted {ast.unparse(part.value)}"
                        )
        elif isinstance(node, ast.Call) and _is_log_call(node):
            template = node.args[0] if node.args else None
            if not (isinstance(template, ast.Constant) and isinstance(template.value, str)):
                shown = ast.unparse(template) if template is not None else "<no args>"
                found.append(f"{label}:{node.lineno} log template is not a literal: {shown}")
    return found


@pytest.mark.parametrize("name", CONNECTORS)
def test_connector_raises_and_logs_never_interpolate_unredacted_values(name):
    source = (CONNECTOR_DIR / name).read_text(encoding="utf-8")
    found = violations(source, name)
    assert not found, "unredacted connector interpolations:\n" + "\n".join(found)


# -- The checker itself: prove it goes red on the exact F1/F2 class, and that a
# redacted sibling is accepted (no false positive). This is the committed
# plant-one-red proof.
_RAW_RAISE = (
    "class C:\n"
    "    def create_record(self, object_type):\n"
    "        raise ConnectorError(f'Failed to create {object_type}')\n"
)
_REDACTED_RAISE = (
    "class C:\n"
    "    def create_record(self, object_type):\n"
    "        raise ConnectorError(f'Failed to create {self._redact_field(object_type)}')\n"
)
_RAW_LOG = (
    "class C:\n"
    "    def go(self, object_type):\n"
    "        self._log.info(f'Created {object_type}')\n"
)


def test_checker_flags_a_raw_caller_value_interpolation():
    assert violations(_RAW_RAISE, "synthetic") != []


def test_checker_accepts_a_redacted_interpolation():
    assert violations(_REDACTED_RAISE, "synthetic") == []


def test_checker_flags_a_non_literal_log_template():
    assert violations(_RAW_LOG, "synthetic") != []


# ---------------------------------------------------------------------------
# Data-side connectors (#2296): the same R-1846 source lint now covers the
# data-side connectors. Every raised driver-exception detail (``{e}``/``{exc}``)
# is redacted through ``self._redact`` / ``redact_secrets``, so any such site is
# ALREADY safe and never appears below. The residual flagged interpolations are
# non-credential value echoes (CRS, SRID, column/table names, filesystem paths,
# write modes, config enums) the caller supplied; each is pinned to a
# fingerprint-bound allow-list entry keyed on the enclosing raise/log statement.
# A newly-added OR edited interpolation changes the statement's canonical-AST
# digest, so it no longer matches its entry and flags RED until re-reviewed --
# in particular a new unredacted ``{e}`` is never pre-listed. This is the
# ``scripts/exception_contracts_allowlist.json`` pattern, not a file exemption.
REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_CONNECTORS = [
    "siege_utilities/analytics/snowflake_connector.py",
    "siege_utilities/geo/spatial_transformations.py",
    "siege_utilities/geo/interpolation/areal.py",
    "siege_utilities/distributed/spark_utils.py",
]
DATA_CONNECTOR_ALLOWLIST = REPO_ROOT / "scripts" / "r1846_data_connector_allowlist.json"


def _canonical_ast(node):
    """Semantic AST serialization stable across Python 3.11-3.15.

    Mirrors scripts/check_exception_contracts.py: ignore absent/empty optional
    fields, preserve node types and populated fields, so an edit to the
    statement invalidates the reviewed allowance (its digest changes).
    """
    import ast as _ast

    if isinstance(node, _ast.AST):
        return (
            type(node).__name__,
            tuple(
                (name, _canonical_ast(value))
                for name, value in sorted(_ast.iter_fields(node))
                if value is not None and value != []
            ),
        )
    if isinstance(node, list):
        return tuple(_canonical_ast(value) for value in node)
    return node


def _digest(node):
    import hashlib

    return hashlib.sha256(repr(_canonical_ast(node)).encode()).hexdigest()[:16]


def keyed_violations(source, relpath):
    """Return fingerprint-keyed R-1846 violations for one data-connector source.

    Each entry: ``{"key", "location", "detail"}``. ``key`` is
    ``<relpath>::<qualname>::<digest>::<n>`` where ``digest`` fingerprints the
    enclosing ``raise``/log statement (so editing it invalidates the key) and
    ``n`` disambiguates multiple unsafe interpolations in one statement.
    """
    tree = ast.parse(source)
    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }

    def enclosing_func(node):
        cur = node
        while cur in parents:
            cur = parents[cur]
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return cur
        return None

    def qualname(node):
        owners = []
        cur = node
        while cur in parents:
            cur = parents[cur]
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                owners.append(cur.name)
        return ".".join(reversed(owners)) or "<module>"

    found = []
    counters = {}

    def emit(stmt_node, detail, lineno):
        prefix = f"{relpath}::{qualname(stmt_node)}::{_digest(stmt_node)}"
        counters[prefix] = counters.get(prefix, 0) + 1
        found.append(
            {
                "key": f"{prefix}::{counters[prefix]}",
                "location": f"{relpath}:{lineno}",
                "detail": detail,
            }
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.Raise):
            func = enclosing_func(node)
            assigns = _assignments(func) if func else {}
            acc = []
            _message_strings(node.exc, assigns, set(), acc)
            for joined in acc:
                for part in joined.values:
                    if isinstance(part, ast.FormattedValue) and not _is_safe(
                        part.value, assigns, set()
                    ):
                        emit(node, ast.unparse(part.value), part.value.lineno)
        elif isinstance(node, ast.Call) and _is_log_call(node):
            template = node.args[0] if node.args else None
            if not (isinstance(template, ast.Constant) and isinstance(template.value, str)):
                shown = ast.unparse(template) if template is not None else "<no args>"
                emit(node, f"log template {shown}", node.lineno)
    return found


def _load_data_allowlist():
    import json

    if not DATA_CONNECTOR_ALLOWLIST.exists():
        return {}
    allow = json.loads(DATA_CONNECTOR_ALLOWLIST.read_text(encoding="utf-8"))
    assert isinstance(allow, dict), "allow-list must be a JSON object"
    assert all(
        isinstance(reason, str) and reason.strip() for reason in allow.values()
    ), "every allow-list entry must carry a nonempty justification"
    return allow


@pytest.mark.parametrize("relpath", DATA_CONNECTORS)
def test_data_connector_interpolations_redacted_or_reviewed(relpath):
    """Every flagged interpolation in a data connector is redacted or pinned.

    A site is clean only if it is redacted (never reaches here) or its exact
    enclosing statement is fingerprint-listed. An unredacted ``{e}`` is never
    pre-listed, so it fails here until it is redacted.
    """
    allow = _load_data_allowlist()
    source = (REPO_ROOT / relpath).read_text(encoding="utf-8")
    unlisted = [v for v in keyed_violations(source, relpath) if v["key"] not in allow]
    assert not unlisted, "unlisted (redact the site, or review+fingerprint it):\n" + "\n".join(
        f"  {v['location']}  {v['detail']}\n    key: {v['key']}" for v in unlisted
    )


def test_data_connector_allowlist_has_no_stale_entries():
    """Every allow-list key still matches a live violation.

    Keeps the list honest: a redaction or statement edit drops the old digest,
    so its stale entry must be removed in the same change (and a re-review
    recorded for the new digest).
    """
    allow = _load_data_allowlist()
    live = set()
    for relpath in DATA_CONNECTORS:
        source = (REPO_ROOT / relpath).read_text(encoding="utf-8")
        live.update(v["key"] for v in keyed_violations(source, relpath))
    stale = sorted(key for key in allow if key not in live)
    assert not stale, "stale allow-list entries (remove them):\n" + "\n".join(stale)


# -- Tamper proof: injecting a fake UNREDACTED credential interpolation into
# each data connector's real source must produce an unlisted violation (the
# committed plant-one-red for #2296). A redacted sibling must not.
@pytest.mark.parametrize("relpath", DATA_CONNECTORS)
def test_injected_unredacted_credential_flags_red(relpath):
    allow = _load_data_allowlist()
    source = (REPO_ROOT / relpath).read_text(encoding="utf-8")
    raw = source + (
        "\n\ndef _r1846_tamper_probe(self, conn_secret):\n"
        "    raise RuntimeError(f'injected leak: {conn_secret}')\n"
    )
    unlisted = [v for v in keyed_violations(raw, relpath) if v["key"] not in allow]
    assert unlisted, f"extended lint failed to flag an injected unredacted interpolation in {relpath}"


@pytest.mark.parametrize("relpath", DATA_CONNECTORS)
def test_injected_redacted_credential_is_accepted(relpath):
    allow = _load_data_allowlist()
    source = (REPO_ROOT / relpath).read_text(encoding="utf-8")
    redacted = source + (
        "\n\ndef _r1846_tamper_probe_ok(self, conn_secret):\n"
        "    raise RuntimeError(f'injected leak: {redact_secrets(str(conn_secret))}')\n"
    )
    before = {v["key"] for v in keyed_violations(source, relpath) if v["key"] not in allow}
    after = {v["key"] for v in keyed_violations(redacted, relpath) if v["key"] not in allow}
    assert after == before, f"a redacted interpolation should add no violation in {relpath}"
