"""MSM Code Mode: 2-Tool-Schnittstelle (`search` + `execute`) mit isolierter Docker-Sandbox."""

from services.code_mode.catalog import (
    CatalogEntry,
    build_allowed_catalog,
    namespace_overview,
    search_catalog,
)
from services.code_mode.tools import (
    CODE_MODE_TOOL_DEFS,
    CODE_MODE_TOOL_NAMES,
    EXECUTE_TOOL_DEF,
    SEARCH_TOOL_DEF,
    CodeModeExecutionOutcome,
    execute_code_mode_script,
    execute_code_mode_search,
)

__all__ = [
    "CODE_MODE_TOOL_DEFS",
    "CODE_MODE_TOOL_NAMES",
    "CatalogEntry",
    "CodeModeExecutionOutcome",
    "EXECUTE_TOOL_DEF",
    "SEARCH_TOOL_DEF",
    "build_allowed_catalog",
    "execute_code_mode_script",
    "execute_code_mode_search",
    "namespace_overview",
    "search_catalog",
]
