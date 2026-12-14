"""Entry point for the standalone executables. The build settings are the ``nuitka-project`` lines below.

Build with ``python -m nuitka packaging/ellinetircd_exe.py`` from the repository root, after ``pip install .``
(see docs/building-executables.md).
"""

# nuitka-project: --onefile
# nuitka-project: --output-dir=build/nuitka
# nuitka-project: --assume-yes-for-downloads
# nuitka-project: --remove-output
#
# Plugins are found by scanning packages when the server starts, so Nuitka must include all of them,
# with their data files (the SQL, the Lua and example plugin files) and the package metadata (for the version)
# nuitka-project: --include-package=ellinetircd
# nuitka-project: --include-package-data=ellinetircd
# nuitka-project: --include-distribution-metadata=ellinetircd
# nuitka-project: --include-package=lupa
# nuitka-project: --include-package=argon2
# nuitka-project: --include-package=_argon2_cffi_bindings
# nuitka-project: --nofollow-import-to=pytest
# nuitka-project: --nofollow-import-to=tests
#
# nuitka-project-if: {OS} == "Windows":
#    nuitka-project: --output-filename=ellinetircd-windows-x86_64.exe
#    nuitka-project: --windows-console-mode=force
#    nuitka-project: --company-name=ElliNet13
#    nuitka-project: --product-name=ElliNetIRCd
#    nuitka-project: --file-description="ElliNetIRCd, an asynchronous IRC server"
# nuitka-project-if: {OS} == "Linux":
#    nuitka-project: --output-filename=ellinetircd-linux-x86_64
# nuitka-project-if: {OS} == "Darwin":
#    nuitka-project: --output-filename=ellinetircd-macos

from ellinetircd.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
