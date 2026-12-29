"""光学ガラスマップ統合ツール"""
import os
import sys

# Anacondaを activate せずに起動すると sqlite3 / PyQt5 のDLLが見つからないため、PATHを補う
_lib = os.path.join(sys.prefix, "Library", "bin")
if os.name == "nt" and os.path.isdir(_lib) and _lib.lower() not in os.environ.get("PATH", "").lower().split(os.pathsep):
    os.environ["PATH"] = _lib + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(_lib)
