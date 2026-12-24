"""
Architecture analysis and diagram generation for siege_utilities package.
"""

import ast
import logging
import inspect
import importlib
import os
import tempfile
import types
from pathlib import Path
from typing import Dict, Any, Optional
import json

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
    'analyze_class',
    'analyze_function',
    'analyze_module',
    'analyze_package_structure',
    'generate_architecture_diagram',
    'generate_markdown_diagram',
    'generate_poetry_toml',
    'generate_pyproject_toml',
    'generate_requirements_txt',
    'generate_rst_diagram',
    'generate_text_diagram',
    'generate_uv_toml',
    'main',
]

log = logging.getLogger(__name__)

_PACKAGE = "siege_utilities"


def _is_setup_call(node: Any) -> bool:
    """True for a call to ``setup(...)`` or ``setuptools.setup(...)``.

    The original guard only matched the bare ``setup`` name imported via
    ``from setuptools import setup``; the equally common attribute form
    ``setuptools.setup(...)`` (an ``ast.Attribute``) has no ``.id`` and was
    silently skipped, yielding an empty dependency/metadata set.
    """
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == 'setup'
    if isinstance(func, ast.Attribute):
        return func.attr == 'setup'
    return False


def _toml_basic_string(value: Any) -> str:
    """Render ``value`` as a quoted, escaped TOML basic string.

    Interpolating a raw value (e.g. a description containing a double quote)
    straight into ``"..."`` produces invalid TOML; this escapes the TOML
    basic-string special characters so the generated file always parses.
    """
    s = str(value)
    s = (s.replace('\\', '\\\\')
          .replace('"', '\\"')
          .replace('\n', '\\n')
          .replace('\r', '\\r')
          .replace('\t', '\\t'))
    return f'"{s}"'


def _atomic_write_text(output_path: str, content: str) -> None:
    """Write ``content`` to ``output_path`` atomically.

    A temp file in the destination directory is written in full and then
    ``os.replace``'d over the target. The destination is never truncated in
    place, so a failure mid-generation leaves any existing file untouched —
    unlike opening the target directly in ``'w'`` mode, which zeroes it before
    a single byte of new content is known to be good.
    """
    out = Path(output_path)
    parent = out.parent if str(out.parent) not in ('', '.') else Path('.')
    fd, tmp = tempfile.mkstemp(dir=str(parent), prefix='.sg_arch_', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content)
        os.replace(tmp, str(out))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _attribute_kind(item: Any) -> Optional[str]:
    """Classify a module attribute without evaluating lazy objects.

    ``inspect.isfunction``/``isclass``/``ismodule`` are ``isinstance`` checks,
    which read ``item.__class__`` when it differs from ``type(item)``. Django's
    ``LazyObject`` sets itself up on that read (``staticfiles_storage`` raises
    ``ImproperlyConfigured`` without ``STATIC_URL``). ``type(item)`` never
    consults ``__class__``, and agrees with ``isinstance`` for ordinary objects.
    """
    item_type = type(item)
    if issubclass(item_type, types.FunctionType):
        return "function"
    if issubclass(item_type, type):
        return "class"
    if issubclass(item_type, types.ModuleType):
        return "module"
    return None


def _is_package_module(module: types.ModuleType) -> bool:
    """True for ``siege_utilities`` and its submodules, decided by name.

    Governs recursion only: ``_analyze_module`` descends into a submodule
    attribute only when this is true. A file-path test matched every installed
    package on CI, where the virtualenv lives under
    ``.../siege_utilities/siege_utilities/.venv``. Module attributes of the
    top-level package are still analyzed by ``analyze_package_structure``.
    """
    name = getattr(module, "__name__", "")
    return name == _PACKAGE or name.startswith(_PACKAGE + ".")


def analyze_package_structure(package_name: str = "siege_utilities") -> Dict[str, Any]:
    """
    Analyze the structure of the siege_utilities package.

    Args:
        package_name: Name of the package to analyze

    Returns:
        Dictionary containing package structure analysis
    """
    try:
        package = importlib.import_module(package_name)
        package_path = Path(package.__file__).parent

        structure = {
            "package_name": package_name,
            "package_path": str(package_path),
            "modules": {},
            "functions": {},
            "classes": {},
            "total_functions": 0,
            "total_classes": 0,
            "module_count": 0
        }

        # Analyze package structure
        for item_name in dir(package):
            if not item_name.startswith('_'):
                item = getattr(package, item_name)

                if _attribute_kind(item) == "module":
                    module_info = analyze_module(item, item_name)
                    structure["modules"][item_name] = module_info
                    structure["module_count"] += 1
                    structure["total_functions"] += module_info.get("function_count", 0)
                    structure["total_classes"] += module_info.get("class_count", 0)

                    # Collect all functions and classes
                    for func_name, func_info in module_info.get("functions", {}).items():
                        full_name = f"{item_name}.{func_name}"
                        structure["functions"][full_name] = func_info

                    for class_name, class_info in module_info.get("classes", {}).items():
                        full_name = f"{item_name}.{class_name}"
                        structure["classes"][full_name] = class_info

        return structure

    except ImportError as e:
        return {"error": f"Could not import package {package_name}: {e}"}
    except (AttributeError, TypeError, ValueError) as e:
        return {"error": f"Error analyzing package: {e}"}

def analyze_module(module, module_name: str) -> Dict[str, Any]:
    """
    Analyze a single module within the package.

    Args:
        module: The module object to analyze
        module_name: Name of the module

    Returns:
        Dictionary containing module analysis
    """
    return _analyze_module(module, module_name, set())


def _analyze_module(module, module_name: str, seen: set) -> Dict[str, Any]:
    """Recursive worker for :func:`analyze_module`.

    ``seen`` carries the set of already-visited module names so a cyclic
    module graph (siege_utilities submodules re-export one another) terminates
    instead of recursing until ``RecursionError``.
    """
    module_info = {
        "name": module_name,
        "path": getattr(module, '__file__', 'Unknown'),
        "functions": {},
        "classes": {},
        "function_count": 0,
        "class_count": 0,
        "submodules": {}
    }

    module_id = getattr(module, "__name__", None) or module_name
    if module_id in seen:
        module_info["note"] = "already analyzed (cycle avoided)"
        return module_info
    seen.add(module_id)

    try:
        for item_name in dir(module):
            if not item_name.startswith('_'):
                item = getattr(module, item_name)
                kind = _attribute_kind(item)

                if kind == "function":
                    func_info = analyze_function(item, item_name)
                    module_info["functions"][item_name] = func_info
                    module_info["function_count"] += 1

                elif kind == "class":
                    class_info = analyze_class(item, item_name)
                    module_info["classes"][item_name] = class_info
                    module_info["class_count"] += 1

                elif kind == "module" and hasattr(item, '__file__'):
                    # Only analyze submodules of our package, decided by module
                    # name: a path test matches every installed package on CI.
                    if _is_package_module(item):
                        submodule_info = _analyze_module(item, item_name, seen)
                        module_info["submodules"][item_name] = submodule_info

    except (AttributeError, TypeError, ValueError, ImportError) as e:
        module_info["error"] = f"Error analyzing module {module_name}: {e}"

    return module_info

def analyze_function(func, func_name: str) -> Dict[str, Any]:
    """
    Analyze a single function.

    Args:
        func: The function object to analyze
        func_name: Name of the function

    Returns:
        Dictionary containing function analysis
    """
    try:
        signature = inspect.signature(func)
        doc = inspect.getdoc(func) or "No documentation"

        return {
            "name": func_name,
            "signature": str(signature),
            "doc": doc[:100] + "..." if len(doc) > 100 else doc,
            "module": func.__module__,
            "filename": inspect.getfile(func) if hasattr(func, '__file__') else 'Unknown'
        }
    except (ValueError, TypeError, AttributeError, OSError) as e:
        return {
            "name": func_name,
            "error": f"Error analyzing function: {e}"
        }

def analyze_class(cls, class_name: str) -> Dict[str, Any]:
    """
    Analyze a single class.

    Args:
        cls: The class object to analyze
        class_name: Name of the class

    Returns:
        Dictionary containing class analysis
    """
    try:
        methods = {}
        for method_name in dir(cls):
            if not method_name.startswith('_'):
                method = getattr(cls, method_name)
                # Classify by actual type, as _attribute_kind does: the
                # isinstance-based inspect checks read a lazy class
                # attribute's __class__ and set it up.
                method_type = type(method)
                if issubclass(method_type, (types.FunctionType, types.MethodType)):
                    methods[method_name] = analyze_function(method, method_name)

        doc = inspect.getdoc(cls) or "No documentation"

        return {
            "name": class_name,
            "doc": doc[:100] + "..." if len(doc) > 100 else doc,
            "methods": methods,
            "method_count": len(methods),
            "module": cls.__module__,
            "filename": inspect.getfile(cls) if hasattr(cls, '__file__') else 'Unknown'
        }
    except (ValueError, TypeError, AttributeError, OSError) as e:
        return {
            "name": class_name,
            "error": f"Error analyzing class: {e}"
        }

def generate_architecture_diagram(output_format: str = "text",
                                output_file: Optional[str] = None,
                                include_details: bool = True) -> str:
    """
    Generate an architecture diagram of the siege_utilities package.

    Args:
        output_format: Output format ('text', 'json', 'markdown', 'rst')
        output_file: Optional file path to save output
        include_details: Whether to include detailed function/class information

    Returns:
        Generated architecture diagram as string
    """
    # Analyze package structure
    structure = analyze_package_structure()

    if "error" in structure:
        return f"Error: {structure['error']}"

    # Generate diagram based on format
    if output_format == "text":
        diagram = generate_text_diagram(structure, include_details)
    elif output_format == "json":
        diagram = json.dumps(structure, indent=2, default=str)
    elif output_format == "markdown":
        diagram = generate_markdown_diagram(structure, include_details)
    elif output_format == "rst":
        diagram = generate_rst_diagram(structure, include_details)
    else:
        return f"Unsupported output format: {output_format}"

    # Save to file if specified
    if output_file:
        try:
            with open(output_file, 'w', encoding='utf-8') as f:
                f.write(diagram)
            log_info(f"Architecture diagram saved to: {output_file}")
        except OSError as e:
            log_warning(f"Could not save to {output_file}: {e}")

    return diagram

def generate_text_diagram(structure: Dict[str, Any], include_details: bool) -> str:
    """Generate a text-based architecture diagram."""
    lines = []
    lines.append("Siege Utilities Package Architecture")
    lines.append("=" * 50)
    lines.append(f"Package: {structure['package_name']}")
    lines.append(f"Total Functions: {structure['total_functions']}")
    lines.append(f"Total Classes: {structure['total_classes']}")
    lines.append(f"Modules: {structure['module_count']}")
    lines.append("")

    for module_name, module_info in structure["modules"].items():
        lines.append(f"[Module] {module_name}/")

        if include_details:
            if module_info.get("functions"):
                lines.append(f"  [Functions] ({module_info['function_count']}):")
                for func_name in list(module_info["functions"].keys())[:5]:  # Show first 5
                    lines.append(f"    - {func_name}")
                if len(module_info["functions"]) > 5:
                    lines.append(f"    ... and {len(module_info['functions']) - 5} more")

            if module_info.get("classes"):
                lines.append(f"  [Classes] ({module_info['class_count']}):")
                for class_name in list(module_info["classes"].keys())[:3]:  # Show first 3
                    lines.append(f"    - {class_name}")
                if len(module_info["classes"]) > 3:
                    lines.append(f"    ... and {len(module_info['classes']) - 3} more")

            if module_info.get("submodules"):
                lines.append(f"  [Submodules] ({len(module_info['submodules'])}):")
                for submodule_name in module_info["submodules"].keys():
                    lines.append(f"    - {submodule_name}")

        lines.append("")

    return "\n".join(lines)

def generate_markdown_diagram(structure: Dict[str, Any], include_details: bool) -> str:
    """Generate a markdown-based architecture diagram."""
    lines = []
    lines.append("# Siege Utilities Package Architecture")
    lines.append("")
    lines.append(f"**Package:** {structure['package_name']}  ")
    lines.append(f"**Total Functions:** {structure['total_functions']}  ")
    lines.append(f"**Total Classes:** {structure['total_classes']}  ")
    lines.append(f"**Modules:** {structure['module_count']}")
    lines.append("")

    for module_name, module_info in structure["modules"].items():
        lines.append(f"## {module_name}")
        lines.append("")

        if include_details:
            if module_info.get("functions"):
                lines.append(f"### Functions ({module_info['function_count']})")
                lines.append("")
                for func_name in list(module_info["functions"].keys())[:10]:
                    lines.append(f"- `{func_name}`")
                if len(module_info["functions"]) > 10:
                    lines.append(f"- ... and {len(module_info['functions']) - 10} more")
                lines.append("")

            if module_info.get("classes"):
                lines.append(f"### Classes ({module_info['class_count']})")
                lines.append("")
                for class_name in list(module_info["classes"].keys())[:5]:
                    lines.append(f"- `{class_name}`")
                if len(module_info["classes"]) > 5:
                    lines.append(f"- ... and {len(module_info['classes']) - 5} more")
                lines.append("")

    return "\n".join(lines)

def generate_rst_diagram(structure: Dict[str, Any], include_details: bool) -> str:
    """Generate a reStructuredText-based architecture diagram."""
    lines = []
    lines.append("Siege Utilities Package Architecture")
    lines.append("=" * 50)
    lines.append("")
    lines.append(f"**Package:** {structure['package_name']}")
    lines.append(f"**Total Functions:** {structure['total_functions']}")
    lines.append(f"**Total Classes:** {structure['total_classes']}")
    lines.append(f"**Modules:** {structure['module_count']}")
    lines.append("")

    for module_name, module_info in structure["modules"].items():
        lines.append(f"{module_name}")
        lines.append("-" * len(module_name))
        lines.append("")

        if include_details:
            if module_info.get("functions"):
                lines.append(f"Functions ({module_info['function_count']}):")
                lines.append("")
                for func_name in list(module_info["functions"].keys())[:10]:
                    lines.append(f"- {func_name}")
                if len(module_info["functions"]) > 10:
                    lines.append(f"- ... and {len(module_info['functions']) - 10} more")
                lines.append("")

            if module_info.get("classes"):
                lines.append(f"Classes ({module_info['class_count']}):")
                lines.append("")
                for class_name in list(module_info["classes"].keys())[:5]:
                    lines.append(f"- {class_name}")
                if len(module_info["classes"]) > 5:
                    lines.append(f"- ... and {len(module_info['classes']) - 5} more")
                lines.append("")

    return "\n".join(lines)

def main():
    """Command-line interface for architecture diagram generation."""
    import argparse

    parser = argparse.ArgumentParser(description="Generate Siege Utilities architecture diagram")
    parser.add_argument("--format", choices=["text", "json", "markdown", "rst"],
                       default="text", help="Output format")
    parser.add_argument("--output", help="Output file path")
    parser.add_argument("--no-details", action="store_true",
                       help="Exclude detailed function/class information")

    args = parser.parse_args()

    diagram = generate_architecture_diagram(
        output_format=args.format,
        output_file=args.output,
        include_details=not args.no_details
    )

    if not args.output:
        log_info(diagram)

# =====================================================
# PACKAGE FORMAT GENERATION FUNCTIONS
# =====================================================

def generate_requirements_txt(setup_py_path: str = "setup.py", output_path: str = "requirements.txt") -> bool:
    """
    Generate requirements.txt from setup.py dependencies.

    This function parses a setup.py file using AST (Abstract Syntax Tree) to extract
    the install_requires list and generates a requirements.txt file with the same
    dependencies. This is useful for projects that want to maintain both setup.py
    and requirements.txt for different deployment scenarios.

    Args:
        setup_py_path (str): Path to the setup.py file to parse. Defaults to "setup.py".
        output_path (str): Path where the requirements.txt file will be written.
                          Defaults to "requirements.txt".

    Returns:
        bool: True if the requirements.txt file was generated successfully,
              False if there was an error.

    Raises:
        FileNotFoundError: If the setup.py file doesn't exist.
        SyntaxError: If the setup.py file contains invalid Python syntax.

    Examples:
        >>> success = generate_requirements_txt("setup.py", "requirements.txt")  # doctest: +SKIP
        >>> success = generate_requirements_txt("my_setup.py", "my_requirements.txt")  # doctest: +SKIP

    Note:
        This function only extracts the 'install_requires' list from setup.py.
        Optional dependencies (extras_require) are not included in the output.
    """
    try:
        import ast
        from pathlib import Path

        setup_path = Path(setup_py_path)
        if not setup_path.exists():
            log_error(f"{setup_py_path} not found")
            return False

        # Read and parse setup.py
        with open(setup_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # Parse AST to extract dependencies
        tree = ast.parse(content)
        dependencies = []

        for node in ast.walk(tree):
            if _is_setup_call(node):
                for keyword in node.keywords:
                    if keyword.arg == 'install_requires' and isinstance(keyword.value, ast.List):
                        for elt in keyword.value.elts:
                            if isinstance(elt, ast.Constant):
                                dependencies.append(elt.value)

        # Write requirements.txt atomically — build the full content first so a
        # pre-existing requirements.txt is never truncated to 0 bytes before we
        # know the new content is good.
        req_content = ''.join(f"{dep}\n" for dep in dependencies)
        _atomic_write_text(output_path, req_content)

        log_info(f"Generated {output_path} with {len(dependencies)} dependencies")
        return True

    except (OSError, SyntaxError, ValueError, AttributeError) as e:
        log_error(f"Error generating requirements.txt: {e}")
        return False

def generate_pyproject_toml(setup_py_path: str = "setup.py", output_path: str = "pyproject.toml") -> bool:
    """
    Generate pyproject.toml from setup.py for Poetry/UV compatibility.

    This function converts a traditional setup.py file to a modern pyproject.toml
    file that is compatible with both Poetry and UV package managers. The generated
    file follows the PEP 621 standard for project metadata and includes all
    dependencies, optional dependencies, and package information from the original
    setup.py file.

    Args:
        setup_py_path (str): Path to the setup.py file to parse. Defaults to "setup.py".
        output_path (str): Path where the pyproject.toml file will be written.
                          Defaults to "pyproject.toml".

    Returns:
        bool: True if the pyproject.toml file was generated successfully,
              False if there was an error.

    Raises:
        FileNotFoundError: If the setup.py file doesn't exist.
        SyntaxError: If the setup.py file contains invalid Python syntax.

    Examples:
        >>> success = generate_pyproject_toml("setup.py", "pyproject.toml")  # doctest: +SKIP
        >>> success = generate_pyproject_toml("my_setup.py", "pyproject.toml")  # doctest: +SKIP

    Note:
        The generated pyproject.toml uses setuptools as the build backend by default.
        This ensures compatibility with existing pip-based workflows while enabling
        modern package managers like UV and Poetry to work with the project.
    """
    try:
        import ast
        from pathlib import Path

        setup_path = Path(setup_py_path)
        if not setup_path.exists():
            log_error(f"{setup_py_path} not found")
            return False

        # Read and parse setup.py
        with open(setup_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # Parse AST to extract package info
        tree = ast.parse(content)
        package_info = {}

        for node in ast.walk(tree):
            if _is_setup_call(node):
                for keyword in node.keywords:
                    if keyword.arg in ['name', 'version', 'description', 'author', 'author_email', 'url']:
                        if isinstance(keyword.value, ast.Constant):
                            package_info[keyword.arg] = keyword.value.value
                    elif keyword.arg == 'install_requires' and isinstance(keyword.value, ast.List):
                        deps = []
                        for elt in keyword.value.elts:
                            if isinstance(elt, ast.Constant):
                                deps.append(elt.value)
                        package_info['dependencies'] = deps
                    elif keyword.arg == 'extras_require' and isinstance(keyword.value, ast.Dict):
                        extras = {}
                        for key, value in zip(keyword.value.keys, keyword.value.values):
                            if isinstance(key, ast.Constant) and isinstance(value, ast.List):
                                extra_deps = []
                                for elt in value.elts:
                                    if isinstance(elt, ast.Constant):
                                        extra_deps.append(elt.value)
                                extras[key.value] = extra_deps
                        package_info['optional_dependencies'] = extras
                    elif keyword.arg == 'python_requires' and isinstance(keyword.value, ast.Constant):
                        package_info['python_requires'] = keyword.value.value

        # Generate pyproject.toml content (string values escaped as TOML basic
        # strings so quotes/newlines in metadata never produce invalid TOML).
        toml_content = f'''[build-system]
requires = ["setuptools>=61.0", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = {_toml_basic_string(package_info.get('name', 'unknown-package'))}
version = {_toml_basic_string(package_info.get('version', '0.1.0'))}
description = {_toml_basic_string(package_info.get('description', ''))}
readme = "README.md"
requires-python = {_toml_basic_string(package_info.get('python_requires', '>=3.8'))}
authors = [
    {{name = {_toml_basic_string(package_info.get('author', 'Unknown'))}, email = {_toml_basic_string(package_info.get('author_email', ''))}}}
]

dependencies = [
'''

        for dep in package_info.get('dependencies', []):
            toml_content += f'    {_toml_basic_string(dep)},\n'

        toml_content += "]\n"

        if package_info.get('optional_dependencies'):
            toml_content += "\n[project.optional-dependencies]\n"
            for extra_name, extra_deps in package_info['optional_dependencies'].items():
                toml_content += f"{extra_name} = [\n"
                for dep in extra_deps:
                    toml_content += f'    {_toml_basic_string(dep)},\n'
                toml_content += "]\n"

        if package_info.get('url'):
            toml_content += f'\n[project.urls]\nHomepage = {_toml_basic_string(package_info["url"])}\n'

        toml_content += '\n[tool.setuptools.packages.find]\nwhere = ["."]\ninclude = ["*"]\n'

        # Write pyproject.toml atomically (never truncate an existing file in place)
        _atomic_write_text(output_path, toml_content)

        log_info(f"Generated {output_path} from {setup_py_path}")
        return True

    except (OSError, SyntaxError, ValueError, AttributeError) as e:
        log_error(f"Error generating pyproject.toml: {e}")
        return False

def generate_poetry_toml(setup_py_path: str = "setup.py", output_path: str = "pyproject.toml") -> bool:
    """
    Generate Poetry-compatible pyproject.toml from setup.py.

    This function converts a traditional setup.py file to a pyproject.toml file
    specifically formatted for Poetry package management. The generated file uses
    Poetry's specific configuration format with [tool.poetry] sections and
    poetry-core as the build backend.

    Args:
        setup_py_path (str): Path to the setup.py file to parse. Defaults to "setup.py".
        output_path (str): Path where the pyproject.toml file will be written.
                          Defaults to "pyproject.toml".

    Returns:
        bool: True if the pyproject.toml file was generated successfully,
              False if there was an error.

    Raises:
        FileNotFoundError: If the setup.py file doesn't exist.
        SyntaxError: If the setup.py file contains invalid Python syntax.

    Examples:
        >>> success = generate_poetry_toml("setup.py", "pyproject.toml")  # doctest: +SKIP
        >>> success = generate_poetry_toml("my_setup.py", "pyproject.toml")  # doctest: +SKIP

    Note:
        The generated file uses Poetry's specific format with [tool.poetry] sections.
        This file can be used directly with Poetry commands like 'poetry install'
        and 'poetry build'. Development dependencies are placed in the
        [tool.poetry.group.dev.dependencies] section.
    """
    try:
        import ast
        from pathlib import Path

        setup_path = Path(setup_py_path)
        if not setup_path.exists():
            log_error(f"{setup_py_path} not found")
            return False

        # Read and parse setup.py
        with open(setup_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # Parse AST to extract package info
        tree = ast.parse(content)
        package_info = {}

        for node in ast.walk(tree):
            if _is_setup_call(node):
                for keyword in node.keywords:
                    if keyword.arg in ['name', 'version', 'description', 'author', 'author_email', 'url']:
                        if isinstance(keyword.value, ast.Constant):
                            package_info[keyword.arg] = keyword.value.value
                    elif keyword.arg == 'install_requires' and isinstance(keyword.value, ast.List):
                        deps = []
                        for elt in keyword.value.elts:
                            if isinstance(elt, ast.Constant):
                                deps.append(elt.value)
                        package_info['dependencies'] = deps
                    elif keyword.arg == 'extras_require' and isinstance(keyword.value, ast.Dict):
                        extras = {}
                        for key, value in zip(keyword.value.keys, keyword.value.values):
                            if isinstance(key, ast.Constant) and isinstance(value, ast.List):
                                extra_deps = []
                                for elt in value.elts:
                                    if isinstance(elt, ast.Constant):
                                        extra_deps.append(elt.value)
                                extras[key.value] = extra_deps
                        package_info['optional_dependencies'] = extras
                    elif keyword.arg == 'python_requires' and isinstance(keyword.value, ast.Constant):
                        package_info['python_requires'] = keyword.value.value

        # Generate Poetry pyproject.toml content (string values escaped as TOML
        # basic strings so quotes/newlines in metadata never produce invalid TOML).
        _author_line = f"{package_info.get('author', 'Unknown')} <{package_info.get('author_email', '')}>"
        _pkg_include = package_info.get('name', 'unknown_package').replace('-', '_')
        toml_content = f'''[tool.poetry]
name = {_toml_basic_string(package_info.get('name', 'unknown-package'))}
version = {_toml_basic_string(package_info.get('version', '0.1.0'))}
description = {_toml_basic_string(package_info.get('description', ''))}
authors = [{_toml_basic_string(_author_line)}]
readme = "README.md"
packages = [{{include = {_toml_basic_string(_pkg_include)}}}]

[tool.poetry.dependencies]
python = {_toml_basic_string(package_info.get('python_requires', '>=3.8'))}
'''

        for dep in package_info.get('dependencies', []):
            toml_content += f'{_toml_basic_string(dep)}\n'

        if package_info.get('optional_dependencies'):
            toml_content += "\n[tool.poetry.group.dev.dependencies]\n"
            for extra_name, extra_deps in package_info['optional_dependencies'].items():
                if extra_name == 'dev':
                    for dep in extra_deps:
                        toml_content += f'{_toml_basic_string(dep)}\n'

        if package_info.get('url'):
            toml_content += f'\n[tool.poetry.urls]\nHomepage = {_toml_basic_string(package_info["url"])}\n'

        toml_content += '\n[build-system]\nrequires = ["poetry-core"]\nbuild-backend = "poetry.core.masonry.api"\n'

        # Write pyproject.toml atomically (never truncate an existing file in place)
        _atomic_write_text(output_path, toml_content)

        log_info(f"Generated Poetry-compatible {output_path} from {setup_py_path}")
        return True

    except (OSError, SyntaxError, ValueError, AttributeError) as e:
        log_error(f"Error generating Poetry pyproject.toml: {e}")
        return False

def generate_uv_toml(setup_py_path: str = "setup.py", output_path: str = "pyproject.toml") -> bool:
    """
    Generate UV-compatible pyproject.toml from setup.py.

    This function converts a traditional setup.py file to a pyproject.toml file
    that is compatible with UV package manager. UV uses the standard PEP 621
    format for pyproject.toml, so this function delegates to generate_pyproject_toml()
    which produces the correct format.

    Args:
        setup_py_path (str): Path to the setup.py file to parse. Defaults to "setup.py".
        output_path (str): Path where the pyproject.toml file will be written.
                          Defaults to "pyproject.toml".

    Returns:
        bool: True if the pyproject.toml file was generated successfully,
              False if there was an error.

    Raises:
        FileNotFoundError: If the setup.py file doesn't exist.
        SyntaxError: If the setup.py file contains invalid Python syntax.

    Examples:
        >>> success = generate_uv_toml("setup.py", "pyproject.toml")  # doctest: +SKIP
        >>> success = generate_uv_toml("my_setup.py", "pyproject.toml")  # doctest: +SKIP

    Note:
        UV uses the standard PEP 621 format for pyproject.toml, which is the same
        format used by the standard generate_pyproject_toml() function. This ensures
        compatibility with both UV and other modern package managers.
    """
    # UV uses the same format as standard pyproject.toml
    return generate_pyproject_toml(setup_py_path, output_path)

if __name__ == "__main__":
    main()
