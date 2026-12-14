# Standalone executables

Every release gets a single-file executable for Linux (`ellinetircd-linux-x86_64`) and Windows
(`ellinetircd-windows-x86_64.exe`), built with [Nuitka](https://nuitka.net/) by the `executables` job of
`.github/workflows/packaging.yml`. Each comes with a `.sha256` checksum. They need no Python installed:

```bash
chmod +x ellinetircd-linux-x86_64
./ellinetircd-linux-x86_64
```

The first start unpacks the program into a temporary folder, so it takes a moment. The server writes its
`ellinetircd.toml`, `accounts.db` and friends in the folder you start it from, and loads plugins from the `plugins`
folder there. Python and Lua plugin files work as usual.

## Building one yourself

You need a C compiler (gcc, or MSVC on Windows) and, on Linux, `patchelf`.

```bash
pip install . nuitka zstandard
python -m nuitka packaging/ellinetircd_exe.py
python packaging/smoke_test.py build/nuitka/ellinetircd-linux-x86_64
```

The build settings are the `nuitka-project` lines at the top of `packaging/ellinetircd_exe.py`. Plugins are found
by scanning packages while the server runs, so the whole `ellinetircd` package, its data files and its metadata are
included explicitly, and so are the native packages `lupa` and `argon2`. `packaging/smoke_test.py` starts the
executable and checks NickServ (SQL file, password hashing), a Python plugin and a Lua plugin, the things a
compiler is most likely to break.
