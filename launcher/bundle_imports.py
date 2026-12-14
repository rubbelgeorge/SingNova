"""Prints the modules the tools import, as hidden imports for PyInstaller (the tools are loaded at run time)."""

import ast
import sys
from pathlib import Path

folder = Path(sys.argv[1])
local = {path.stem for path in folder.glob("*.py")}
names = set()
for path in folder.glob("*.py"):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            if node.module == "PIL":  # PIL submodules: Image, ...
                names.update(f"PIL.{alias.name}" for alias in node.names)
print("\n".join(sorted(name for name in names if name.split(".")[0] not in local)))
