# Personal LLDB formatters for RBX types.
#
# Loaded by ~/.lldbinit before the game-engine .lldbinit, so it also installs
# a compatibility shim for a CLion/Luau naming conflict (see below).
#
# Provides:
#   - RBX::Instance (and all derived types): shows "Name" [ClassName]
#   - std::shared_ptr<RBX::Instance>: same, handles null
#   - Math types: Vector4, Quaternion, CoordinateFrame, RigidTransform,
#     Color3uint8, Color4uint8, Matrix3, Matrix4
#   - RBX::Name: shows the str field

from __future__ import annotations

import builtins
import sys
import types as _types
import lldb
from typing import Optional, Set

_LOG_PREFIX = "[roblox_formatters]"
DEBUG_SUMMARIES = False


def _log(msg: str) -> None:
    print(f"{_LOG_PREFIX} {msg}", flush=True)


# ---------------------------------------------------------------------------
# CLion / Luau lldb_formatters name-collision fix
#
# The game-engine .lldbinit does:
#   command script import Client/Luau/tools/lldb_formatters.py
# which registers a flat file module named "lldb_formatters" in sys.modules.
# CLion then tries to import lldb_formatters.lldb_qt_init (its bundled Qt
# formatter) as a submodule — which fails because a flat module cannot have
# submodules.  We fix this by wrapping builtins.__import__: when that specific
# error fires, we give lldb_formatters a __path__ and return an empty stub for
# the submodule so CLion's setup can proceed without errors.
# ---------------------------------------------------------------------------

_real_import = builtins.__import__


def _lldb_formatters_compat_import(name, globals=None, locals=None, fromlist=(), level=0):
    try:
        result = _real_import(name, globals, locals, fromlist, level)
    except ModuleNotFoundError as exc:
        if "'lldb_formatters' is not a package" not in str(exc):
            raise
        lf = sys.modules.get("lldb_formatters")
        if lf is not None and not hasattr(lf, "__path__"):
            lf.__path__ = []
        # Stub submodules from both sources:
        #   "import lldb_formatters.lldb_qt_init"  → name is the dotted path, fromlist is empty
        #   "from lldb_formatters import lldb_qt_init" → name is 'lldb_formatters', fromlist has it
        attrs_to_stub = list(fromlist or [])
        if name.startswith("lldb_formatters."):
            submod = name[len("lldb_formatters."):]
            if submod and submod not in attrs_to_stub:
                attrs_to_stub.append(submod)
        for attr in attrs_to_stub:
            fullname = f"lldb_formatters.{attr}"
            if fullname not in sys.modules:
                stub = _types.ModuleType(fullname)
                sys.modules[fullname] = stub
                if lf is not None:
                    setattr(lf, attr, stub)
        result = _real_import(name, globals, locals, fromlist, level)
    _maybe_patch_rbx_formatters()
    return result


builtins.__import__ = _lldb_formatters_compat_import


# ---------------------------------------------------------------------------
# Performance patches for rbx_lldb_formatters (game-engine package)
#
# These are applied via the import hook above the moment
# rbx_lldb_formatters.formatters_common is loaded — before the package's
# `from .formatters_common import *` rebinds names in the package namespace —
# so LLDB ends up registering the improved versions.
# ---------------------------------------------------------------------------

def _rbx_get_int_member(valobj: lldb.SBValue, name: str, default: int = 0) -> int:
    child = valobj.GetChildMemberWithName(name)
    v = child.GetValue() if child.IsValid() else None
    return int(v) if v is not None else default


def _sshm_improved_update(self) -> None:
    """Drop-in replacement for SmallSplitHashMap_SyntheticProvider.update.

    Fixes two issues in the original:
    - Each field was fetched via GetChildMemberWithName twice (once for the
      null-check, once for the value).
    - The table scan looped over every bucket (O(table_size)) even when only a
      handful of items are present.  We now exit as soon as itemCount valid
      indices are found (O(live_items) in the common case).
    """
    self.valid_items_indices = set()
    self.items = self.valobj.GetChildMemberWithName("items")
    self.item_type = self.items.GetType().GetPointeeType()
    self.item_size = self.item_type.GetByteSize()
    self.item_limit = _rbx_get_int_member(self.valobj, "itemLimit")
    self.item_mask  = _rbx_get_int_member(self.valobj, "itemMask")
    self.table_bits = _rbx_get_int_member(self.valobj, "tableBits")
    if self.table_bits == 0:
        return

    self.table_num_elements = 1 << self.table_bits
    self.table = self.valobj.GetChildMemberWithName("table")
    self.table_element_type = self.table.GetType().GetPointeeType()
    self.table_element_size = self.table_element_type.GetByteSize()

    item_count = _rbx_get_int_member(self.valobj, "itemCount")
    for i in range(self.table_num_elements):
        offset = i * self.table_element_size
        table_element_value = int(
            self.table.CreateChildAtOffset(f"[{i}]", offset, self.table_element_type).GetValue()
        )
        items_idx = table_element_value & self.item_mask
        if items_idx < self.item_limit:
            self.valid_items_indices.add(items_idx)
            if len(self.valid_items_indices) >= item_count:
                break


def _sshm_improved_summary(valobj: lldb.SBValue, internal_dict={}) -> str:
    """Read itemCount/itemLimit directly — no table scan needed for the summary."""
    impl = valobj.GetNonSyntheticValue().GetChildMemberWithName("impl")
    return (
        f"itemCount={_rbx_get_int_member(impl, 'itemCount')}, "
        f"itemLimit={_rbx_get_int_member(impl, 'itemLimit')},"
    )


def _maybe_patch_rbx_formatters() -> None:
    """Patch SmallSplitHashMap once rbx_lldb_formatters.formatters_common is loaded.

    Called after every import through our hook; the guard makes it a no-op
    after the first successful patch.
    """
    fc = sys.modules.get("rbx_lldb_formatters.formatters_common")
    if fc is None or getattr(fc, "_natvis_patched", False):
        return
    fc._natvis_patched = True

    # Mutate the class in-place so the patch survives the subsequent
    # `from .formatters_common import *` rebinding in __init__.py.
    fc.SmallSplitHashMap_SyntheticProvider.update = _sshm_improved_update

    # Replace the module-level function while we're still inside the
    # __import__ call for formatters_common, before `import *` copies
    # names into the rbx_lldb_formatters package namespace.
    fc.SmallSplitHashMap_SummaryProvider = _sshm_improved_summary

    _log("patched SmallSplitHashMap formatters")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _canonical_class_type(sbtype: lldb.SBType) -> lldb.SBType:
    t = sbtype
    while t.IsValid():
        if t.IsTypedefType():
            t = t.GetTypedefedType()
        elif t.IsPointerType() or t.IsReferenceType():
            t = t.GetPointeeType()
        else:
            break
    return t


def _is_record_type(t: lldb.SBType) -> bool:
    if not t.IsValid():
        return False
    try:
        tc = t.GetTypeClass()
    except Exception:
        return False
    return tc in (lldb.eTypeClassClass, lldb.eTypeClassStruct)


# Cache results of inheritance walks keyed by canonical type name.
# Type names are stable within a session so this is safe across steps.
_instance_cache: dict[str, bool] = {}


def _inherits_rbx_instance(sbtype: lldb.SBType) -> bool:
    t = _canonical_class_type(sbtype)
    if not t.IsValid() or not _is_record_type(t):
        return False
    name = t.GetName() or ""
    if name in _instance_cache:
        return _instance_cache[name]
    result = _inherits_rbx_instance_walk(t)
    if name:
        _instance_cache[name] = result
    return result


def _inherits_rbx_instance_walk(t: lldb.SBType) -> bool:
    seen: Set[str] = set()
    stack = [t]
    while stack:
        cur = stack.pop()
        if not cur.IsValid():
            continue
        name = cur.GetName()
        if not name or name in seen:
            continue
        if name == "RBX::Instance":
            return True
        seen.add(name)
        try:
            n = cur.GetNumberOfDirectBaseClasses()
        except Exception:
            n = 0
        for i in range(n):
            base = cur.GetDirectBaseClassAtIndex(i)
            if base.IsValid():
                bt = base.GetType()
                if bt.IsValid():
                    stack.append(bt)
    return False


def _as_unsigned(v: lldb.SBValue, default: int = 0) -> int:
    if not v.IsValid():
        return default
    return int(v.GetValueAsUnsigned(default))


def _is_zero(v: lldb.SBValue) -> bool:
    if not v.IsValid():
        return True
    if v.GetType().IsPointerType():
        return v.GetValueAsUnsigned(0) == 0
    return v.GetValueAsUnsigned(1) == 0


def _member(val: lldb.SBValue, *names: str) -> lldb.SBValue:
    cur = val
    for n in names:
        if not cur.IsValid():
            return lldb.SBValue()
        nxt = cur.GetChildMemberWithName(n)
        if not nxt.IsValid():
            return lldb.SBValue()
        cur = nxt
    return cur


def _read_std_string(val: lldb.SBValue) -> str:
    """Read a std::string via LLDB's built-in formatter (strips surrounding quotes)."""
    if not val.IsValid():
        return ""
    s = val.GetSummary()
    if s:
        return s.strip('"')
    v = val.GetValue()
    return v.strip('"') if v else ""


def _stringview_from_data_length(data: lldb.SBValue, length: lldb.SBValue) -> Optional[str]:
    n = _as_unsigned(length, 0)
    if n == 0:
        return ""
    err = lldb.SBError()
    process = data.GetProcess()
    if not process.IsValid():
        return None
    addr = data.GetValueAsUnsigned(0)
    if addr == 0:
        return ""
    mem = process.ReadMemory(addr, n, err)
    if err.Fail() or mem is None:
        return None
    try:
        return mem.decode("utf-8", errors="replace")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# RBX::Instance — display name + class name
# ---------------------------------------------------------------------------

def _instance_display_name(val: lldb.SBValue) -> str:
    """Follow name.ptr->innerData.value (Flyweight<std::string>) to the display name."""
    name_flyweight = val.GetChildMemberWithName("name")
    if not name_flyweight.IsValid():
        return ""
    ptr = name_flyweight.GetChildMemberWithName("ptr")
    if not ptr.IsValid() or _is_zero(ptr):
        return ""
    inner = _member(ptr.Dereference(), "innerData", "value")
    if not inner.IsValid():
        return ""
    s = inner.GetSummary()
    if s:
        return s.strip('"')
    # Fallback: treat as StringView (Data + Length)
    data = inner.GetChildMemberWithName("Data")
    ln = inner.GetChildMemberWithName("Length")
    if data.IsValid() and ln.IsValid():
        raw = _stringview_from_data_length(data, ln)
        return raw if raw is not None else ""
    v = inner.GetValue()
    return v.strip('"') if v else ""


def _instance_class_name(val: lldb.SBValue) -> str:
    """Follow descriptor->name.str (RBX::Name::str is const std::string) to the class name."""
    descriptor = val.GetChildMemberWithName("descriptor")
    if not descriptor.IsValid() or _is_zero(descriptor):
        return ""
    name_ref = descriptor.Dereference().GetChildMemberWithName("name")
    if not name_ref.IsValid():
        return ""
    str_field = name_ref.GetChildMemberWithName("str")
    if not str_field.IsValid():
        return ""
    return _read_std_string(str_field)


def _value_as_instance_record(valobj: lldb.SBValue) -> Optional[lldb.SBValue]:
    if not valobj.IsValid():
        return None
    t = valobj.GetType()
    if t.IsPointerType() or t.IsReferenceType():
        if valobj.GetValueAsUnsigned(0) == 0:
            return None
        d = valobj.Dereference()
        return d if d.IsValid() else None
    return valobj


def rbx_instance_family_name(valobj: lldb.SBValue, internal_dict) -> Optional[str]:
    t = valobj.GetType()
    canonical = _canonical_class_type(t)

    if not _is_record_type(canonical):
        # Non-record types (enums, scalars) matched by the broad regex.
        # Returning None here causes CLion's LLDB to display "none" rather
        # than falling through to the default enum-name display.
        # Delegate back to LLDB's own value string (e.g. "NormalId::Right").
        return valobj.GetValue() or ""

    if not _inherits_rbx_instance(t):
        # A non-Instance RBX struct/class: return empty string so the
        # formatter doesn't clobber the default struct display with "none".
        return ""

    rec = _value_as_instance_record(valobj)
    if rec is None:
        return "null"
    nm = _instance_display_name(rec)
    cls = _instance_class_name(rec)
    if DEBUG_SUMMARIES:
        _log(f"rbx_instance_family_name: type={valobj.GetType().GetName()!r} name={nm!r} class={cls!r}")
    return f'"{nm}" [{cls}]' if cls else f'"{nm}"'


# ---------------------------------------------------------------------------
# std::shared_ptr<RBX::Instance>
# ---------------------------------------------------------------------------

def _shared_ptr_get_ptr(val: lldb.SBValue) -> lldb.SBValue:
    if not val.IsValid():
        return lldb.SBValue()
    for path in (("__ptr_",), ("_Ptr",), ("_Mypair", "_Myval2")):
        cur = val
        ok = True
        for p in path:
            cur = cur.GetChildMemberWithName(p)
            if not cur.IsValid():
                ok = False
                break
        if ok and cur.IsValid():
            if cur.GetType().IsPointerType():
                return cur
            for i in range(cur.GetNumChildren()):
                ch = cur.GetChildAtIndex(i, lldb.eDynamicDontRunTarget, True)
                if ch.IsValid() and ch.GetType().IsPointerType():
                    return ch
    return lldb.SBValue()


def rbx_shared_instance_name(valobj: lldb.SBValue, internal_dict) -> Optional[str]:
    p = _shared_ptr_get_ptr(valobj)
    if not p.IsValid() or _is_zero(p):
        return "null"
    d = p.Dereference()
    if not d.IsValid() or not _inherits_rbx_instance(d.GetType()):
        return None
    return rbx_instance_family_name(d, internal_dict)


# ---------------------------------------------------------------------------
# Module init — register all formatters
# ---------------------------------------------------------------------------

def __lldb_init_module(debugger: lldb.SBDebugger, internal_dict: dict) -> None:
    _log(f"__lldb_init_module: {__file__}")

    debugger.HandleCommand("type category define roblox -enabled true")

    mod = __name__

    # Instance and derived types (broad regex; function filters non-Instance types)
    debugger.HandleCommand(
        f'type summary add --category roblox --python-function {mod}.rbx_instance_family_name '
        r'--regex true -x "^RBX::[A-Za-z0-9_]+$"'
    )
    debugger.HandleCommand(
        f'type summary add --category roblox --python-function {mod}.rbx_shared_instance_name '
        r'--regex true -x "^std::(__1::)?shared_ptr<RBX::Instance>$"'
    )

    # Math types not already covered by rbx_lldb_formatters in the repo
    for cmd in [
        'type summary add --category roblox --summary-string "x=${var.x}, y=${var.y}, z=${var.z}, w=${var.w}" "RBX::Vector4"',
        'type summary add --category roblox --summary-string "x=${var.x}, y=${var.y}, z=${var.z}, w=${var.w}" "RBX::Quaternion"',
        'type summary add --category roblox --summary-string "pos={${var.translation.x}, ${var.translation.y}, ${var.translation.z}}" "RBX::CoordinateFrame"',
        'type summary add --category roblox --summary-string "pos={${var.translation.x}, ${var.translation.y}, ${var.translation.z}}, rot={${var.rotation.x}, ${var.rotation.y}, ${var.rotation.z}, ${var.rotation.w}}" "RBX::RigidTransform"',
        'type summary add --category roblox --summary-string "r=${var.r}, g=${var.g}, b=${var.b}" "RBX::Color3uint8"',
        'type summary add --category roblox --summary-string "r=${var.r}, g=${var.g}, b=${var.b}, a=${var.a}" "RBX::Color4uint8"',
        'type summary add --category roblox --summary-string "${var.str}" "RBX::Name"',
        r'type summary add --category roblox --summary-string "[${var.elt[0][0]}, ${var.elt[0][1]}, ${var.elt[0][2]}; ${var.elt[1][0]}, ${var.elt[1][1]}, ${var.elt[1][2]}; ${var.elt[2][0]}, ${var.elt[2][1]}, ${var.elt[2][2]}]" "RBX::Matrix3"',
        r'type summary add --category roblox --summary-string "[${var.elt[0][0]}, ${var.elt[0][1]}, ${var.elt[0][2]}, ${var.elt[0][3]}; ${var.elt[1][0]}, ${var.elt[1][1]}, ${var.elt[1][2]}, ${var.elt[1][3]}; ${var.elt[2][0]}, ${var.elt[2][1]}, ${var.elt[2][2]}, ${var.elt[2][3]}; ${var.elt[3][0]}, ${var.elt[3][1]}, ${var.elt[3][2]}, ${var.elt[3][3]}]" "RBX::Matrix4"',
    ]:
        debugger.HandleCommand(cmd)

    _log("registration finished")
