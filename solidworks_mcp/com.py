"""
Helpers for late-bound SolidWorks COM objects
---------------------------------------------
SolidWorks 2025 is reached through late binding (pywin32 dynamic dispatch):

* zero-argument members (GetTitle, GetType, FirstFeature, GetNextFeature, ...)
  run as soon as they are accessed, so adding "()" fails  -> use val()
* methods that take arguments are sometimes mistaken for properties
                                                          -> use call()
* numeric arrays must be passed as VT_ARRAY | VT_R8        -> use arr()

These helpers are also injected into execute_python scripts.
"""

import glob
import json
import os
import types

import pythoncom
import win32com.client

NOCALL = win32com.client.VARIANT(pythoncom.VT_DISPATCH, None)   # empty Callout argument
DEFAULT_PLANES = ("front", "top", "right")                       # order of the three default planes


def val(obj, name):
    """Read a zero-argument member, whether pywin32 exposes it as a property or a method."""
    member = getattr(obj, name)
    return member() if isinstance(member, types.MethodType) else member


def call(obj, name, *args):
    """Call a method that takes arguments, forcing method (not property) semantics."""
    obj._FlagAsMethod(name)
    return getattr(obj, name)(*args)


def put(obj, name, *args):
    """Write a property that takes arguments: put(manager, "Equation", 3, text), put(table, "Text", row, col, text)."""
    ole = obj._oleobj_
    ole.Invoke(ole.GetIDsOfNames(name), 0, pythoncom.DISPATCH_PROPERTYPUT, False, *args)


def arr(values):
    """Numeric array argument (VT_ARRAY | VT_R8)."""
    return win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(v) for v in values])


def strings(values):
    """String array argument (VT_ARRAY | VT_BSTR)."""
    return win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_BSTR, [str(v) for v in values])


def byref_int(value=0):
    return win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, value)


def byref_bool(value=False):
    return win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_BOOL, value)


def byref_double(value=0.0):
    """Out parameter of type double, e.g. IBody2.GetExtremePoint(dx, dy, dz, x, y, z); read .value."""
    return win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_R8, float(value))


def features(doc):
    """All top-level features of a document, in tree order."""
    out, feat = [], val(doc, "FirstFeature")
    while feat is not None:
        out.append(feat)
        feat = val(feat, "GetNextFeature")
    return out


def feature(doc, name):
    """Top-level feature by name (None if missing)."""
    return next((f for f in features(doc) if f.Name == name), None)


def default_plane_name(doc, which):
    """Actual (possibly localized) name of the default Front/Top/Right plane.

    Names follow the UI language ("Front Plane" vs "정면"), but the three default
    planes are always the first reference planes in the tree, in Front, Top, Right order.
    """
    which = which.lower().replace(" plane", "")
    if which not in DEFAULT_PLANES:
        raise ValueError(f"plane must be one of {DEFAULT_PLANES}")
    planes = []
    feat = val(doc, "FirstFeature")
    while feat is not None and len(planes) < 3:
        if val(feat, "GetTypeName2") == "RefPlane":
            planes.append(feat.Name)
        feat = val(feat, "GetNextFeature")
    return planes[DEFAULT_PLANES.index(which)]


def select(doc, name, type_name, append=False, mark=0, x=0.0, y=0.0, z=0.0):
    """SelectByID2 shortcut. Coordinates are metres (used as the pick point)."""
    return call(doc.Extension, "SelectByID2", name, type_name, x, y, z, append, mark, NOCALL, 0)


class uninterrupted:
    """Switches the idle work of SolidWorks (toolbars, timers, redraws) off between the calls of one job.

    A call from another process waits for that work otherwise. Measured on SolidWorks 2025: 13-20 ms a call with it,
    about 1 ms without. SolidWorks counts: every True needs its own False. Whatever is left over at the end, also from
    a server that was killed in the middle of a call, is taken back, so the user always gets a normal SolidWorks."""

    MOST = 100

    def __init__(self, sw):
        self.sw = sw

    def __enter__(self):
        if self.sw is not None:
            try:
                self.sw.CommandInProgress = True
            except Exception:
                pass                                         # only slower
        return self

    def __exit__(self, *_):
        if self.sw is not None:
            try:
                for _ in range(self.MOST):
                    self.sw.CommandInProgress = False
                    if not self.sw.CommandInProgress:
                        break
            except Exception:
                pass                                         # SolidWorks was closed meanwhile


class switched:
    """System options (toggles) set for a while; the user's own come back afterwards."""

    def __init__(self, sw, toggles):
        self.sw, self.toggles, self.saved = sw, toggles, {}

    def __enter__(self):
        for toggle, state in self.toggles.items():
            try:
                self.saved[toggle] = bool(call(self.sw, "GetUserPreferenceToggle", toggle))
                call(self.sw, "SetUserPreferenceToggle", toggle, state)
            except Exception:
                self.saved.pop(toggle, None)
        return self

    def __exit__(self, *_):
        for toggle, state in self.saved.items():
            try:
                call(self.sw, "SetUserPreferenceToggle", toggle, state)
            except Exception:
                pass


class still:
    """The feature tree and the view of a document are not redrawn after every feature, only once at the end.

    view=False keeps the view alive: a picture or a saved thumbnail is blank without it."""

    def __init__(self, doc, view=True):
        self.doc, self.with_view, self.targets = doc, view, []

    def __enter__(self):
        for owner, name in (("FeatureManager", "EnableFeatureTree"),) + ((("ActiveView", "EnableGraphicsUpdate"),) if self.with_view else ()):
            try:
                target = val(self.doc, owner)
                setattr(target, name, False)
                self.targets.append((target, name))
            except Exception:
                pass                                         # only slower
        return self

    def __exit__(self, *_):
        for target, name in self.targets:
            try:
                setattr(target, name, True)
            except Exception:
                pass                                         # the document was closed meanwhile
        try:
            val(self.doc, "GraphicsRedraw2")
        except Exception:
            pass


class pictures:
    """A view that is drawn and turns at once: SolidWorks animates every zoom to fit for half a second otherwise."""

    def __init__(self, sw, view):
        self.sw, self.view, self.speed, self.was_still = sw, view, None, False

    def __enter__(self):
        try:
            self.was_still = self.view.EnableGraphicsUpdate is False
            if self.was_still:
                self.view.EnableGraphicsUpdate = True
        except Exception:
            pass
        try:
            key = const(self.sw, "swViewAnimationSpeed", 38)
            self.speed = float(call(self.sw, "GetUserPreferenceDoubleValue", key))
            call(self.sw, "SetUserPreferenceDoubleValue", key, 0.0)
        except Exception:
            self.speed = None                                # only slower
        return self

    def __exit__(self, *_):
        try:
            if self.speed is not None:
                call(self.sw, "SetUserPreferenceDoubleValue", const(self.sw, "swViewAnimationSpeed", 38), self.speed)
            if self.was_still:
                self.view.EnableGraphicsUpdate = False
        except Exception:
            pass


def origin_name(doc):
    """Localized name of the origin ("Origin", Korean "원점")."""
    feat = val(doc, "FirstFeature")
    while feat is not None:
        if val(feat, "GetTypeName2") == "OriginProfileFeature":
            return feat.Name
        feat = val(feat, "GetNextFeature")
    raise RuntimeError("the document has no origin feature")


def select_origin(doc, append=False, mark=0, name=None):
    """Select the origin point, also while a sketch is being edited."""
    return select(doc, "Point1@" + (name or origin_name(doc)), "EXTSKETCHPOINT", append, mark)


def pick(entity, append=False, mark=0, doc=None):
    """Select an entity object (edge, face, sketch point, sketch segment, feature).

    Not every object offers the Select methods through late binding (edges and faces inherit them from another
    interface); with doc the selection manager takes the object itself.
    """
    for name, extra in (("Select2", mark), ("Select4", NOCALL)):
        if name == "Select4" and mark:
            break                                        # the mark would be lost
        try:
            if call(entity, name, bool(append), extra):
                return True
        except Exception:
            continue
    if doc is None:
        return False
    if not append:
        call(doc, "ClearSelection2", True)
    manager = val(doc, "SelectionManager")
    data = val(manager, "CreateSelectData")
    data.Mark = mark
    return bool(call(manager, "AddSelectionListObject", entity, data))


_IIDS = {}


def as_interface(sw, obj, name):
    """The same object through another of its interfaces ("ISketchLine", "IEntity", ...), for a member that late
    binding does not find on the interface it was handed."""
    if not _IIDS:
        library = pythoncom.LoadTypeLib(os.path.join(str(val(sw, "GetExecutablePath")), "sldworks.tlb"))
        for i in range(library.GetTypeInfoCount()):
            _IIDS[library.GetDocumentation(i)[0]] = library.GetTypeInfo(i).GetTypeAttr().iid
    return win32com.client.Dispatch(obj._oleobj_.QueryInterface(_IIDS[name], pythoncom.IID_IDispatch))


def selected_count(doc):
    return int(call(val(doc, "SelectionManager"), "GetSelectedObjectCount2", -1))


# ----------------------------------------------------------------------------------------
# enumerations by name, templates
# ----------------------------------------------------------------------------------------
_ENUMS = {}


def enums(sw):
    """{name: value} of every SolidWorks API constant, read once from the installed type library."""
    if _ENUMS:
        return _ENUMS
    from .state import state_dir
    cache = state_dir("cache") / f"swconst-{str(val(sw, 'RevisionNumber')).split('.')[0]}.json"
    try:
        _ENUMS.update(json.loads(cache.read_text(encoding="utf-8")))
        return _ENUMS
    except (OSError, ValueError):
        pass
    library = pythoncom.LoadTypeLib(os.path.join(str(val(sw, "GetExecutablePath")), "swconst.tlb"))
    for i in range(library.GetTypeInfoCount()):
        if library.GetTypeInfoType(i) != pythoncom.TKIND_ENUM:
            continue
        info = library.GetTypeInfo(i)
        for j in range(info.GetTypeAttr().cVars):
            item = info.GetVarDesc(j)
            _ENUMS[info.GetNames(item.memid)[0]] = item.value
    try:
        cache.write_text(json.dumps(_ENUMS), encoding="utf-8")
    except OSError:
        pass
    return _ENUMS


def const(sw, name, fallback=None):
    """Value of a SolidWorks constant such as "swInputDimValOnCreate"; the fallback serves when it cannot be read."""
    try:
        return int(enums(sw)[name])
    except Exception:
        if fallback is None:
            raise RuntimeError(f"SolidWorks constant {name} is not available") from None
        return fallback


# swUserPreferenceStringValue_e: default templates; the file name differs per language, the extension does not.
_TEMPLATES = {"part": (8, ".prtdot"), "assembly": (9, ".asmdot"), "drawing": (10, ".drwdot")}


def template_path(sw, kind, configured=None):
    """Template file for a new document: configured path, SolidWorks default, then any installed template."""
    preference, extension = _TEMPLATES[kind]
    tried = [configured, call(sw, "GetUserPreferenceStringValue", preference)]
    root = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    release = 1992 + int(str(val(sw, "RevisionNumber")).split(".")[0])                  # 33.x is SolidWorks 2025
    for folder in (f"SOLIDWORKS {release}", "SOLIDWORKS*"):
        tried += sorted(glob.glob(os.path.join(root, "SolidWorks", folder, "templates", "**", "*" + extension), recursive=True),
                        key=lambda p: (p.count(os.sep), len(p)))
    return next((p for p in tried if p and os.path.isfile(p)), None)


def new_document(sw, kind="part", configured=None, sheet=(0, 0.0, 0.0)):
    """New part, assembly or drawing. sheet is (paper size, width m, height m) for drawings."""
    template = template_path(sw, kind, configured)
    if template is None:
        raise RuntimeError(f"no {kind} template found: set one in SolidWorks (Options > Default Templates) or in config.json")
    doc = call(sw, "NewDocument", template, *sheet)
    if doc is None:
        raise RuntimeError(f"SolidWorks could not create a {kind} from {template}")
    return doc
