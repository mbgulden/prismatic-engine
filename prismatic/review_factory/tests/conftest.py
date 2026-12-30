"""Pytest conftest for the Review Factory test suite (test package conftest).

RF-M3 (see GRO-4504) intentionally removed the auto-wrap pattern that
previously installed a test-only wrapper on ``ReviewQueue.enqueue_completed_work``
at conftest-load time. Tests that need to enqueue completed work now use
``enqueue_with_defaults`` from ``prismatic.review_factory.testing`` explicitly.

Why this conftest still exists (intentionally empty)
----------------------------------------------------
The file is preserved so that any future Review-Factory-scoped pytest
fixture declarations have a place to live. It is currently a no-op.

Historical context (RF-R2, prior to RF-M3)
------------------------------------------
Before RF-M3, this conftest installed a wrapper at module-load time
that filled in ``result_packet_path`` and ``result_packet_sha256``
defaults for any test that called
``ReviewQueue.enqueue_completed_work`` without supplying them. That
auto-wrap was brittle (see commit ``5e334c1``: install-once sentinel
fix) and is now removed. The canonical bundle-generation logic that
this conftest used to host now lives in
``prismatic.review_factory.testing._get_default_bundle``.

BR-33: shared AST-based import-isolation helper
------------------------------------------------
Pytest loads the whole suite in one process, so ``sys.modules`` is
process-global and monotonic — it reflects every module imported by
*any* test file, not just the one under test. A ``mod not in
sys.modules`` assertion therefore fails in a full-suite run whenever an
unrelated test (e.g. ``test_merge_executor``) has already imported a
"forbidden" module, even when the module under test never imports it.

``assert_module_imports_nothing`` analyzes the module's own source with
``ast`` and returns the absolute module names it imports at module
level (top-level ``import x`` / ``from x import y``). It is order- and
process-state-independent: it measures what the module itself pulls in,
so it stays correct whether the test runs standalone or last in the
suite.
"""

import ast
from pathlib import Path


def module_imports(module_obj):
    """Absolute module names imported at module level by ``module_obj``.

    Walks the top-level ``import x`` / ``from x import y`` statements in
    the module's own source file and returns the set of absolute
    top-level module names referenced (relative imports resolved against
    the module's ``__package__``).
    """
    source = Path(module_obj.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=module_obj.__file__)
    package = module_obj.__package__ or ""
    names = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if node.module:
                    names.add(node.module)
            elif node.module:
                base = (
                    package.rsplit(".", node.level - 1)[0]
                    if node.level > 1
                    else package
                )
                names.add(f"{base}.{node.module}" if base else node.module)
            else:  # from . import x
                names.add(package)
    return names


def assert_module_imports_nothing(module_obj, forbidden):
    """Assert ``module_obj``'s own module-level imports are disjoint from ``forbidden``.

    ``forbidden`` is a list of module-name prefixes; a hit is an import
    whose name equals a forbidden entry or is a submodule of one.
    Order-independent and process-state-independent (unlike a
    ``sys.modules`` membership check).
    """
    imports = module_imports(module_obj)
    bad = [
        m for m in forbidden if any(i == m or i.startswith(m + ".") for i in imports)
    ]
    assert not bad, f"{module_obj.__name__} imports forbidden action paths: {bad}"
