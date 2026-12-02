"""Standalone-plugin architecture contract tests."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "hermes_linear_agent"
HERMES_ROOTS = {"agent", "cron", "gateway", "hermes_cli", "hermes_constants", "tools", "toolsets", "utils"}


def _python_files():
    return sorted(PACKAGE.glob("*.py"))


#: Hermes modules the published plugin API allows the shipped package to import
#: (hermes_cli/data/plugin_api.json). Every entry here was checked against that
#: file. `utils` is deliberately absent: it is core internals, so importing it
#: breaks on any release that moves the module, and `hermes plugins validate`
#: reports it as a catalog rule 9 violation.
PUBLISHED_HERMES_MODULES = {
    # Profile-scoped credential reads under the multiplexing gateway
    # (plugin_api.json group 0; developer-guide/plugins/public-api.md).
    "agent.secret_scope",
    "gateway.config",
    # PlatformEntry fields, to pass display_tier only to hosts that know it (plugin_api.json).
    "gateway.platform_registry",
    "gateway.platforms.base",
    "gateway.platforms.helpers",
    # Routed turn session variables (plugin_api.json: gateway.session_context:get_session_env).
    "gateway.session_context",
    "hermes_cli.cli_output",
    "hermes_cli.config",
    "hermes_cli.setup",
    "hermes_constants",
    "tools.clarify_gateway",
}


def _manifest():
    return yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))


def test_manifest_declares_external_platform_plugin():
    manifest = _manifest()
    assert manifest["name"] == "linear-agent"
    assert manifest["kind"] == "platform"
    assert manifest["version"] == "0.4.2"
    assert manifest["requires_env"] == []


def test_manifest_declares_every_registered_tool():
    """Catalog rule 6: declared capabilities must match what actually registers.

    `hermes plugins validate` fails admission when the two drift, so the drift is
    worth catching here rather than at submission.
    """
    declared = set(_manifest()["provides_tools"])
    source = (PACKAGE / "tools.py").read_text(encoding="utf-8")
    registered = set(re.findall(r'"(linear_agent_[a-z_]+)"', source))
    assert declared == registered


def test_manifest_pins_a_minimum_hermes_version():
    assert re.match(r"^>=\d+\.\d+", str(_manifest()["requires_hermes"]).strip())


def test_package_imports_only_published_hermes_modules():
    """Keep the shipped package on surfaces Hermes publishes to plugin authors.

    Covers plain ``import x`` as well as ``from x import y``: the adapter reaches
    for several of these inside functions, so a top-level-only scan would miss them.
    """
    violations = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            for module in modules:
                if module.split(".")[0] in HERMES_ROOTS and module not in PUBLISHED_HERMES_MODULES:
                    violations.append((path.name, node.lineno, module))
    assert not violations


def test_package_has_no_old_in_tree_namespace():
    for path in _python_files():
        assert "plugins.platforms.linear_agent" not in path.read_text(encoding="utf-8"), path


def test_package_does_not_import_private_hermes_apis():
    violations = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in HERMES_ROOTS:
                    private = [alias.name for alias in node.names if alias.name.startswith("_")]
                    if private:
                        violations.append((path.name, node.module, private))
    assert not violations


def test_tools_register_only_through_plugin_context():
    tools_source = (PACKAGE / "tools.py").read_text(encoding="utf-8")
    registry_source = (PACKAGE / "registry.py").read_text(encoding="utf-8")
    assert "from tools.registry import" not in tools_source
    assert "registry.register(" not in tools_source
    assert "from tools.registry import" not in registry_source
    assert "ctx.register_tool(" in tools_source


def test_pip_entry_point_targets_package_module():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'linear-agent = "hermes_linear_agent"' in pyproject
