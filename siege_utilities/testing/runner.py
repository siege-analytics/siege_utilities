"""
Test runner utilities for siege_utilities.
Provides functions for running different test suites with proper environment setup.
"""

import glob
import os
import re
import sys
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Dict, Any

# Wall-clock bound for a single run_command subprocess. Test commands can be
# slow, but an unbounded wait cascades into a CI hang, so both branches of
# run_command enforce this and convert a timeout into a logged False (#1603).
_RUN_COMMAND_TIMEOUT = 600

# Modes build_pytest_command understands. An unrecognised mode used to fall
# through silently and run the whole suite (#1603); it now raises ValueError.
_VALID_MODES = ("smoke", "fast", "unit", "integration", "coverage", "all")

# Repo root, anchored to this file's location rather than the process cwd, so
# module globbing is robust against test fixtures that chdir elsewhere (#1603).
# runner.py lives at <root>/siege_utilities/testing/runner.py.
_REPO_ROOT = Path(__file__).resolve().parents[2]

# Logical module name -> glob pattern of test files, relative to the repo root
# (run_test_suite requires running from there). The patterns are expanded with
# glob.glob in build_pytest_command: the command is handed to subprocess with
# no shell, so an unexpanded glob reaches pytest as a literal path and pytest
# exits 4 with "file or directory not found" (#1603). The historical
# tests/test_package_discovery.py was removed in #113; the package-discovery
# contract now lives in tests/test_package_metadata_contract.py.
_MODULE_PATTERNS: Dict[str, str] = {
    "core": "tests/test_core_*.py",
    "files": "tests/test_*file*.py",
    "distributed": "tests/test_*spark*.py",
    "geo": "tests/test_*geo*.py",
    "discovery": "tests/test_package_metadata_contract.py",
}

# Import logging functions from main package
try:
    from siege_utilities.core.logging import log_info, log_warning, log_error, log_debug
except ImportError:
    # Fallback if main package not available yet
    def log_info(message): pass
    def log_warning(message): pass
    def log_error(message): pass
    def log_debug(message): pass


__all__ = [
    'run_command',
    'quick_smoke_test',
    'build_pytest_command',
    'run_test_suite',
    'get_test_report',
    'run_comprehensive_test',
]


def run_command(cmd: List[str], description: str, log_file: Optional[str] = None) -> bool:
    """
    Run a command with proper logging and error handling.

    Args:
        cmd: Command to run as list of strings
        description: Human-readable description for logging
        log_file: Optional log file path to write output

    Returns:
        True if command succeeded, False otherwise

    Example:
        >>> from siege_utilities.testing.runner import run_command
        >>> success = run_command(
        >>>     ["python", "-m", "pytest", "tests/"],
        >>>     "Running tests"
        >>> )

    Note:
        This testing helper is intentionally not the top-level
        ``siege_utilities.run_command`` contract. The lazy top-level name
        resolves to ``siege_utilities.files.operations.run_command`` for
        backward compatibility, but remains outside ``siege_utilities.__all__``
        because this testing helper has a different signature.
    """
    # Re-entrancy guard: spawning pytest from inside a running pytest re-runs
    # the whole suite -- including the test that triggered the spawn -- which
    # recurses combinatorially (run_comprehensive_test does exactly this via
    # run_test_suite). Refuse only the pytest-spawn case when
    # PYTEST_CURRENT_TEST is set; other subprocesses (pip install, etc.) are
    # unaffected, and tests that mock run_command never reach this guard.
    # (#1342)
    if os.environ.get("PYTEST_CURRENT_TEST") and "pytest" in [
        str(part) for part in cmd
    ]:
        log_error(
            "Refusing to spawn pytest from within a running pytest "
            "(PYTEST_CURRENT_TEST set): a nested suite re-runs the calling "
            "test and recurses. Invoke the test runner from a shell or REPL."
        )
        return False

    log_info(f"\n{description}")
    log_info(f"Running: {' '.join(cmd)}")
    log_info("-" * 60)

    if log_file:
        with open(log_file, "w", encoding="utf-8") as f:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True
            )
            # communicate() drains stdout AND stderr concurrently, so a child
            # that fills the stderr pipe (>~64 KiB) while we are still reading
            # stdout cannot deadlock the way the previous "read stdout to EOF,
            # then communicate() for stderr" sequence could (#1603). The
            # timeout bounds the wait: without it a hung child blocks forever
            # and cascades into a CI hang.
            try:
                stdout, stderr = process.communicate(timeout=_RUN_COMMAND_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate()
                message = (
                    f"{description} timed out after {_RUN_COMMAND_TIMEOUT}s "
                    f"and was killed"
                )
                log_error(message)
                f.write((stdout or "") + (stderr or "") + message + "\n")
                return False
            for line in (stdout or "").splitlines(keepends=True):
                log_info(line.rstrip())
                f.write(line)
            if stderr:
                log_error(stderr)
                f.write(stderr)
            returncode = process.returncode
    else:
        # 600s default per writing-code:15: test commands can be slow but unbounded
        # waits cascade into CI hangs. This branch has no observability, so the
        # explicit bound is required. A timeout is converted to a logged False
        # rather than propagating TimeoutExpired, because run_command is
        # documented to return bool (#1603).
        try:
            process = subprocess.run(cmd, timeout=_RUN_COMMAND_TIMEOUT)
        except subprocess.TimeoutExpired:
            log_error(
                f"{description} timed out after {_RUN_COMMAND_TIMEOUT}s"
            )
            return False
        returncode = process.returncode

    if returncode == 0:
        log_info(f"{description} completed successfully")
    else:
        log_error(f"{description} failed with return code {returncode}")

    return returncode == 0


def quick_smoke_test() -> bool:
    """
    Run a very quick smoke test to check basic functionality.

    Returns:
        True if smoke test passes, False otherwise

    Example:
        >>> import siege_utilities
        >>> if siege_utilities.quick_smoke_test():
        >>>     print("Basic functionality working!")
    """
    log_info("Quick Smoke Test - Testing basic imports and functions")

    try:
        import siege_utilities
        log_info("Package imports successfully")

        # Test basic functions
        info = siege_utilities.get_package_info()
        log_info(f"Package info: {info['total_functions']} functions found")

        # Test logging
        siege_utilities.log_info("Smoke test message")
        log_info("Logging works")

        # Test string utils
        result = siege_utilities.remove_wrapping_quotes_and_trim('"test"')
        assert result == "test"
        log_info("String utilities work")

        # Test dependencies
        deps = siege_utilities.check_dependencies()
        available_deps = [dep for dep, available in deps.items() if available]
        log_info(f"Dependencies check: {len(available_deps)}/{len(deps)} available")

        log_info("\nBasic smoke test PASSED!")
        return True

    except Exception as e:
        # Runner status: any failure means the smoke test did not pass; report
        # and return False rather than crashing.
        log_error(f"\nBasic smoke test FAILED: {e}")
        return False


def build_pytest_command(
        mode: str = "smoke",
        module: Optional[str] = None,
        parallel: bool = False,
        verbose: bool = False
) -> List[str]:
    """
    Build pytest command based on parameters.

    Args:
        mode: Test mode. One of smoke, fast, unit, integration, coverage, all.
            An unknown mode raises ValueError rather than silently running the
            whole suite.
        module: Specific module to test (core, files, distributed, geo,
            discovery). The pattern is glob-expanded against the current
            working directory (the repo root); a module whose pattern matches
            no test file raises ValueError.
        parallel: Whether to run tests in parallel
        verbose: Whether to use verbose output

    Returns:
        List of command arguments for pytest

    Raises:
        ValueError: if ``mode`` is not a recognised mode, or if ``module`` is
            unknown or its glob pattern matches no test files.

    Example:
        >>> import siege_utilities
        >>> cmd = siege_utilities.build_pytest_command(
        >>>     mode="smoke",
        >>>     module="geo",
        >>>     verbose=True
        >>> )
        >>> print(cmd)
    """
    if mode not in _VALID_MODES:
        raise ValueError(
            f"Unknown test mode {mode!r}; valid modes: {list(_VALID_MODES)}"
        )

    cmd = [sys.executable, "-m", "pytest"]

    # Add verbosity
    if verbose:
        cmd.extend(["-vv", "-s", "--tb=long"])

    # Add parallel execution
    if parallel:
        cmd.extend(["-n", "auto"])

    # Configure based on mode
    if mode == "smoke":
        log_info("Running SMOKE TESTS - Quick tests to find broken functions")
        cmd.extend([
            "-m", "smoke",  # Select the smoke marker, not the whole suite
            "--maxfail=10",  # Stop after 10 failures
            "--tb=short",
            "-x"  # Stop on first failure for quick feedback
        ])

    elif mode == "fast":
        log_info("Running FAST TESTS - Skip slow tests")
        cmd.extend([
            "-m", "not slow",
            "--maxfail=5"
        ])

    elif mode == "unit":
        log_info("Running UNIT TESTS")
        cmd.extend(["-m", "unit or not integration"])

    elif mode == "integration":
        log_info("Running INTEGRATION TESTS")
        cmd.extend(["-m", "integration"])

    elif mode == "coverage":
        log_info("Running COVERAGE ANALYSIS")
        cmd.extend([
            "--cov=siege_utilities",
            "--cov-report=html:htmlcov",
            "--cov-report=term-missing",
            "--cov-report=xml:coverage.xml",
            "--cov-fail-under=60"  # Fail if coverage below 60%
        ])

    elif mode == "all":
        log_info("Running ALL TESTS")
        # No additional filters

    # Filter by module if specified. The pattern is glob-expanded here because
    # subprocess runs with no shell, so an unexpanded glob would reach pytest
    # as a literal path and pytest would exit 4 (#1603). A module that matches
    # nothing fails loudly rather than exiting 4 at run time.
    if module:
        log_info(f"Filtering tests for module: {module}")
        pattern = _MODULE_PATTERNS.get(module)
        if pattern is None:
            raise ValueError(
                f"Unknown test module {module!r}; "
                f"valid modules: {sorted(_MODULE_PATTERNS)}"
            )
        matches = sorted(glob.glob(str(_REPO_ROOT / pattern)))
        if not matches:
            raise ValueError(
                f"Module {module!r} pattern {pattern!r} matched no test files "
                f"under {_REPO_ROOT}."
            )
        # Emit repo-root-relative paths: run_test_suite runs pytest from the
        # repo root, and keeping them relative matches that documented contract.
        cmd.extend(str(Path(m).relative_to(_REPO_ROOT)) for m in matches)

    return cmd


def run_test_suite(
        mode: str = "smoke",
        module: Optional[str] = None,
        parallel: bool = False,
        verbose: bool = False,
        install_deps: bool = False,
        setup_environment: bool = True
) -> bool:
    """
    Run a complete test suite with proper environment setup.

    Args:
        mode: Test mode to run
        module: Specific module to test (optional)
        parallel: Run tests in parallel
        verbose: Verbose output
        install_deps: Install test dependencies first
        setup_environment: Set up environment before running tests

    Returns:
        True if all tests pass, False otherwise

    Example:
        >>> import siege_utilities
        >>> success = siege_utilities.run_test_suite(
        >>>     mode="distributed",
        >>>     verbose=True,
        >>>     setup_environment=True
        >>> )
    """
    log_info("Starting siege-utilities test suite...")

    # Ensure we're in the right directory
    if not Path("siege_utilities").exists():
        log_error("Error: siege_utilities directory not found!")
        log_error("Please run this from the project root directory.")
        return False

    # Create reports directory
    Path("reports").mkdir(exist_ok=True)

    # Set up environment if requested
    if setup_environment:
        log_info("Setting up environment...")
        try:
            import siege_utilities
            if not siege_utilities.setup_spark_environment():
                log_warning("Environment setup had issues, continuing anyway...")
        except Exception as e:
            log_error(f"Environment setup failed: {e}")
            return False

    # Install dependencies if requested
    if install_deps:
        log_info("Installing test dependencies...")
        success = run_command([
            sys.executable, "-m", "pip", "install", "-e", ".[dev]"
        ], "Installing test dependencies")

        if not success:
            log_error("Failed to install test dependencies")
            return False

    # Build and run pytest command
    cmd = build_pytest_command(mode, module, parallel, verbose)
    success = run_command(cmd, f"siege-utilities {mode.upper()} tests")

    # Report results
    if success:
        log_info("\nTests completed successfully!")

        # Show coverage report location if generated
        # `"cov" in cmd` was always False: cmd holds flags like
        # "--cov=siege_utilities", never the bare token "cov" (#1603).
        if mode == "coverage":
            if Path("htmlcov").exists():
                log_info(f"Coverage report: file://{Path('htmlcov/index.html').absolute()}")

        # Show test report location
        if Path("reports/pytest_report.html").exists():
            log_info(f"Test report: file://{Path('reports/pytest_report.html').absolute()}")

    else:
        log_error("\nSome tests failed!")
        log_info("\nDebugging tips:")
        log_info("1. Check the test output above for specific errors")
        log_info("2. Run with verbose=True for more details")
        log_info("3. Run specific test files: pytest tests/test_specific_file.py")
        log_info("4. Run a single test: pytest tests/test_file.py::TestClass::test_method")

    return success


def get_test_report() -> Dict[str, Any]:
    """
    Generate a comprehensive test report.

    Returns:
        Dictionary with test results and system information

    Example:
        >>> import siege_utilities
        >>> report = siege_utilities.get_test_report()
        >>> print(f"Environment healthy: {report['environment_healthy']}")
    """
    report = {
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'environment_healthy': False,
        'diagnostics': {},
        'smoke_test_passed': False,
        'dependencies': {},
        'system_info': {},
        'suggestions': []
    }

    try:
        # Get system info
        import siege_utilities
        report['system_info'] = siege_utilities.get_system_info()

        # Check environment health. diagnose_environment() returns a
        # diagnostics dict, not a bool; keep the full dict and derive the
        # boolean health flag from pydantic v2 availability (the sentinel the
        # runtime guard in siege_utilities.runtime is built around). Guard for
        # a non-dict result so lazy-resolution changes cannot break this.
        diagnostics = siege_utilities.diagnose_environment()
        report['diagnostics'] = diagnostics
        if isinstance(diagnostics, dict):
            report['environment_healthy'] = bool(
                diagnostics.get('pydantic_v2'))
        else:
            report['environment_healthy'] = bool(diagnostics)

        # Run smoke test
        report['smoke_test_passed'] = quick_smoke_test()

        # Check dependencies
        report['dependencies'] = siege_utilities.check_dependencies()

        # Generate suggestions
        if not report['environment_healthy']:
            report['suggestions'].append("Run siege_utilities.setup_spark_environment()")

        if not report['smoke_test_passed']:
            report['suggestions'].append("Check package installation and imports")

        missing_deps = [dep for dep, available in report['dependencies'].items()
                        if not available and dep in ['pyspark']]
        if missing_deps:
            report['suggestions'].append(f"Install missing dependencies: {missing_deps}")

    except (ImportError, AttributeError, ValueError) as e:
        report['error'] = str(e)
        report['suggestions'].append("Check siege_utilities package installation")

    return report


def run_comprehensive_test() -> bool:
    """
    Run comprehensive testing including environment, smoke tests, and full test suite.

    Returns:
        True if all tests pass, False otherwise

    Example:
        >>> import siege_utilities
        >>> if siege_utilities.run_comprehensive_test():
        >>>     print("Everything is working perfectly!")
    """
    log_info("Running comprehensive test suite...")

    all_passed = True

    # Step 1: Environment diagnostics
    log_info("\nStep 1: Environment Diagnostics")
    try:
        import siege_utilities
        # diagnose_environment() returns a diagnostics dict; derive the health
        # flag from pydantic v2 availability (the runtime guard's sentinel)
        # rather than treating the truthy dict as a boolean. Guard for a
        # non-dict result so lazy-resolution changes cannot break this.
        diagnostics = siege_utilities.diagnose_environment()
        if isinstance(diagnostics, dict):
            env_healthy = bool(diagnostics.get('pydantic_v2'))
        else:
            env_healthy = bool(diagnostics)
        if not env_healthy:
            log_warning("Environment issues detected, but continuing...")
            all_passed = False
    except Exception as e:
        log_error(f"Environment diagnostics failed: {e}")
        all_passed = False

    # Step 2: Smoke test
    log_info("\nStep 2: Smoke Test")
    smoke_passed = quick_smoke_test()
    if not smoke_passed:
        log_error("Smoke test failed - stopping comprehensive test")
        return False

    # Step 3: Dependency check
    log_info("\nStep 3: Dependency Check")
    try:
        import siege_utilities
        deps = siege_utilities.check_dependencies()
        available = sum(1 for available in deps.values() if available)
        total = len(deps)
        log_info(f"Dependencies: {available}/{total} available")

        if not deps.get('pyspark', False):
            log_warning("PySpark not available - some tests may be skipped")
    except Exception as e:
        log_error(f"Dependency check failed: {e}")
        all_passed = False

    # Step 4: Run test suites
    test_modes = ["smoke", "unit"]

    for mode in test_modes:
        log_info(f"\nStep 4.{test_modes.index(mode) + 1}: {mode.upper()} Tests")
        test_passed = run_test_suite(mode=mode, verbose=False, setup_environment=False)
        if not test_passed:
            log_error(f"{mode.upper()} tests failed")
            all_passed = False

    # Final report
    log_info("\n" + "=" * 60)
    if all_passed:
        log_info("COMPREHENSIVE TEST PASSED!")
        log_info("Environment is healthy")
        log_info("All smoke tests passed")
        log_info("All unit tests passed")
    else:
        log_warning("COMPREHENSIVE TEST HAD ISSUES")
        log_info("Check the logs above for specific problems")
        log_info("Run siege_utilities.get_test_report() for detailed analysis")

    return all_passed
