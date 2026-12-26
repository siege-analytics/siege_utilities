Shell Operations
================

The shell operations module runs external commands **safely**. Every command is
validated by :func:`~siege_utilities.files.shell.validate_command_safety`
before execution — the command name must be on an allow-list, and arguments are
checked for shell metacharacters, path traversal, and known sensitive paths —
so there is no "run an arbitrary shell string" entry point.

The pre-refactor helpers (``execute_command``, ``execute_shell_command``,
``run_background_process``, ``kill_process``, ``get_process_info``) were removed;
use :func:`~siege_utilities.files.shell.run_subprocess`.

Module Overview
---------------

.. automodule:: siege_utilities.files.shell
   :members:
   :show-inheritance:

Usage
-----

``run_subprocess`` takes an argv list (or a string, which is split), applies the
safety validation, runs the command with a timeout, and returns its stdout as a
string. Pass ``allow_list=`` to extend the default allowed-command set
(:data:`~siege_utilities.files.shell.ALLOWED_COMMANDS`). A rejected command
raises :class:`~siege_utilities.files.shell.SecurityError`.

.. code-block:: python

   from siege_utilities.files.shell import run_subprocess, SecurityError

   # argv form (preferred) — no shell interpolation
   out = run_subprocess(["git", "status", "--short"], timeout=30)
   print(out)

   try:
       run_subprocess("rm -rf /")        # not on the allow-list
   except SecurityError as exc:
       print(f"refused: {exc}")
