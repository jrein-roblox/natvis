# Roblox debugger visualizers

This repository holds **Visual Studio natvis** definitions and a **CLion / LLDB** port for debugging Roblox C++ on macOS.

## Visual Studio (Windows)

- **[RobloxCommon.natvis](RobloxCommon.natvis)** — Natvis rules for common Roblox types (instances, reflection, containers, etc.).
- Install per your team’s Visual Studio workflow (often alongside PDBs or via natvis search path).

## CLion on macOS (LLDB)

CLion’s macOS debugger is **stock LLDB**. It does **not** load `.natvis` (Natvis is tied to the MSVC LLDB fork on Windows). The replacement here is a Python formatter module plus a project **`.lldbinit`**.

### Files

| Path | Purpose |
|------|--------|
| [lldb/roblox_formatters.py](lldb/roblox_formatters.py) | Registers LLDB **type summaries** in the `roblox` category (currently: Instance **display name** for `RBX::Instance` subclasses and `shared_ptr<RBX::Instance>`). |
| [.lldbinit](.lldbinit) | Imports `lldb/roblox_formatters.py` when LLDB starts with this directory as the working directory. |

### One-time setup

1. Allow LLDB to load a **project** `.lldbinit` (security-sensitive; only for trees you trust). In **`~/.lldbinit`** add:

   ```lldb
   settings set target.load-cwd-lldbinit true
   ```

2. Open the **same folder** in CLion as the run/debug **working directory** (usually the project root that contains `.lldbinit`), or merge these files into your main repo root.

3. Start debugging. Importing [lldb/roblox_formatters.py](lldb/roblox_formatters.py) prints **`[roblox_formatters] …`** lines to the **LLDB** console so you can confirm load. You can also run:

   ```lldb
   type summary list
   ```

   Summaries under category **`roblox`** should appear.

   For per-variable formatter tracing, set **`DEBUG_SUMMARIES = True`** at the top of `roblox_formatters.py` (noisy).

If the project `.lldbinit` is not picked up (different working directory), import manually once per session:

```lldb
command script import /absolute/path/to/natvis/lldb/roblox_formatters.py
```

### What the LLDB script does (current)

- **Types named** `RBX::Something` **with a single identifier** (`Something` is one word): if DWARF says the class **inherits from** `RBX::Instance`, the debugger’s one-line value shows the instance **name** (same `name` / flyweight path as natvis).
- **`std::shared_ptr<RBX::Instance>`** (and `std::__1::shared_ptr<…>`): shows that name for the pointee, or `empty` for null.

Types under nested namespaces (for example `RBX::Reflection::…`) are **not** matched by the current regex; extend the patterns in [lldb/roblox_formatters.py](lldb/roblox_formatters.py) if you need those.

Full **RobloxCommon.natvis** coverage remains in the `.natvis` file for Visual Studio; the Python side is intentionally minimal for LLDB.

## References

- [CLion: Debugger options](https://www.jetbrains.com/help/clion/configuring-debugger-options.html) (LLDB, `.lldbinit`)
- [LLDB: Python formatters](https://lldb.llvm.org/use/variable.html)
