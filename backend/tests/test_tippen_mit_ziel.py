"""Typing only into a checked text target, and the answer says whether the text arrived.

Windows, controls and the keyboard are rebuilt here: no real window is read, no key is pressed,
the clipboard is not touched.
"""

import asyncio
import importlib.util
import sys
import types
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import mcp_bridge

PFAD = Path(__file__).resolve().parents[1] / "moire_agents" / "agents" / "handoff" / "screen_description.py"


def _modul():
    spec = importlib.util.spec_from_file_location("screen_description_ziel", PFAD)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


class _Wert:
    def __init__(self, wert, nur_lesen=False):
        self.Value = wert
        self.IsReadOnly = nur_lesen


class _Bereich:
    def __init__(self, text):
        self._text = text

    def GetText(self, grenze):
        return self._text[:grenze]


class _TextMuster:
    def __init__(self, text):
        self.DocumentRange = _Bereich(text)


class _Fenster:
    NativeWindowHandle = 4711


class _Knoten:
    ClassName = ""
    AutomationId = ""
    IsEnabled = True
    IsKeyboardFocusable = True
    IsPassword = False
    HasKeyboardFocus = False

    def __init__(self, art="EditControl", name="Feld", wert=None, text=None, kinder=(), **mehr):
        self.ControlTypeName = art
        self.Name = name
        self._wert, self._text, self._kinder = wert, text, list(kinder)
        for k, v in mehr.items():
            setattr(self, k, v)

    def GetChildren(self):
        return self._kinder

    def GetSelectionItemPattern(self):
        return None

    def GetValuePattern(self):
        return self._wert

    def GetTextPattern(self):
        return _TextMuster(self._text) if self._text is not None else None

    def GetTopLevelControl(self):
        return _Fenster()


class _Uia:
    def __init__(self, fokus=None, wurzel=None):
        self._fokus, self._wurzel = fokus, wurzel

    def GetFocusedControl(self):
        if isinstance(self._fokus, Exception):
            raise self._fokus
        return self._fokus

    def GetForegroundControl(self):
        return self._wurzel


# ── What the service reports about the focus ─────────────────────────────────


def test_a_focused_edit_field_is_a_text_target_and_its_text_stays_inside():
    m = _modul()
    fokus = m._describe_focus(_Uia(_Knoten("EditControl", name="Betreff", wert=_Wert("Erfundener Inhalt"))))
    assert (fokus["success"], fokus["is_text_target"], fokus["readable"], fokus["length"]) == (True, True, True, 17)
    assert fokus["window_hwnd"] == 4711 and len(fokus["digest"]) == 64
    assert "Erfundener" not in repr(fokus) and "Betreff" not in repr(fokus)  # no name, no text


def test_a_document_is_a_text_target_and_is_read_through_the_text_pattern():
    m = _modul()
    fokus = m._describe_focus(_Uia(_Knoten("DocumentControl", text="abc")))
    assert (fokus["is_text_target"], fokus["readable"], fokus["length"]) == (True, True, 3)


@pytest.mark.parametrize("knoten", [
    _Knoten("TabItemControl"),                                   # the tab strip of an editor
    _Knoten("ButtonControl"),
    _Knoten("ListItemControl"),
    _Knoten("EditControl", wert=_Wert("x", nur_lesen=True)),     # read-only field
    _Knoten("EditControl", wert=_Wert("x"), IsEnabled=False),
])
def test_other_controls_are_not_a_text_target(knoten):
    assert _modul()._describe_focus(_Uia(knoten))["is_text_target"] is False


def test_a_control_without_readable_text_says_so():
    fokus = _modul()._describe_focus(_Uia(_Knoten("EditControl")))
    assert (fokus["is_text_target"], fokus["readable"]) == (True, False) and "length" not in fokus


def test_an_unreadable_focus_is_reported_as_failure():
    m = _modul()
    assert m._describe_focus(_Uia(None))["success"] is False
    assert m._describe_focus(_Uia(RuntimeError("COM")))["success"] is False


def test_the_element_walk_lists_documents_and_says_where_the_focus_is():
    m = _modul()
    wurzel = _Knoten("WindowControl", name="Fenster", kinder=[
        _Knoten("TabItemControl", name="Reiter"),
        _Knoten("DocumentControl", name="Textbereich", text="", HasKeyboardFocus=True),
    ])
    ergebnis = m._walk_actionable(_Uia(wurzel=wurzel), None, 50, m.time.monotonic() + 5)
    arten = {e["control_type"]: e for e in ergebnis["elements"]}
    assert set(arten) == {"TabItemControl", "DocumentControl"}
    assert arten["DocumentControl"]["has_keyboard_focus"] is True
    assert arten["TabItemControl"]["has_keyboard_focus"] is False


# ── The type action with a checked target ────────────────────────────────────


@pytest.fixture
def tasten(monkeypatch):
    """Clipboard and keyboard replaced by recorders; the focus is answered from a list."""
    import mcp_server_handoff as mcp
    from agents.handoff import screen_description

    gesendet = []
    ablage = types.SimpleNamespace(inhalt="vorher", haelt=True)

    def kopie(t):
        gesendet.append(("kopie", len(t)))
        if ablage.haelt:
            ablage.inhalt = t

    monkeypatch.setitem(sys.modules, "pyperclip", types.SimpleNamespace(copy=kopie, paste=lambda: ablage.inhalt))
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(hotkey=lambda *k: gesendet.append(("taste", k))))
    antworten = []

    async def fokus():
        return antworten.pop(0)

    async def gleich(_sekunden):
        return None

    monkeypatch.setattr(screen_description, "handle_focused_element", fokus)
    monkeypatch.setattr(mcp.asyncio, "sleep", gleich)
    return types.SimpleNamespace(mcp=mcp, gesendet=gesendet, fokus=antworten, ablage=ablage)


def _feld(digest="a", laenge=0, **mehr):
    return {"success": True, "control_type": "DocumentControl", "is_text_target": True, "is_password": False,
            "readable": True, "digest": digest, "length": laenge, "window_hwnd": 4711, **mehr}


def _tippe(tasten, text="Hallo Welt"):
    return asyncio.run(tasten.mcp.handle_action("type", {"text": text, "require_text_target": True}))


def test_text_arrives_in_a_text_field(tasten):
    tasten.fokus[:] = [_feld("a", 0), _feld("b", 10)]
    ergebnis = _tippe(tasten)
    assert (ergebnis["success"], ergebnis["sent"], ergebnis["arrived"]) == (True, True, True)
    assert (ergebnis["length_before"], ergebnis["length_after"]) == (0, 10)
    assert tasten.gesendet == [("kopie", 10), ("taste", ("ctrl", "v"))]
    assert "digest" not in repr(ergebnis)


def test_sent_but_nothing_changed_is_not_a_success(tasten):
    tasten.fokus[:] = [_feld("a", 0), _feld("a", 0)]
    ergebnis = _tippe(tasten)
    assert (ergebnis["success"], ergebnis["sent"], ergebnis["arrived"], ergebnis["error"]) == (
        False, True, False, "nicht_angekommen")


@pytest.mark.parametrize("fokus, fehler", [
    ({"success": True, "control_type": "TabItemControl", "is_text_target": False, "is_password": False}, "kein_textziel"),
    ({"success": True, "control_type": "ButtonControl", "is_text_target": False, "is_password": False}, "kein_textziel"),
    ({"success": True, "control_type": "EditControl", "is_text_target": True, "is_password": True}, "kennwortfeld"),
    ({"success": False, "error": "uiautomation unavailable"}, "ziel_nicht_pruefbar"),
])
def test_without_a_safe_target_nothing_is_sent(tasten, fokus, fehler):
    tasten.fokus[:] = [fokus]
    ergebnis = _tippe(tasten)
    assert (ergebnis["success"], ergebnis["sent"], ergebnis["error"]) == (False, False, fehler)
    assert tasten.gesendet == []


def test_no_paste_when_the_clipboard_does_not_hold_the_text(tasten):
    tasten.ablage.haelt = False
    tasten.fokus[:] = [_feld("a", 0)]
    ergebnis = _tippe(tasten)
    assert (ergebnis["success"], ergebnis["sent"], ergebnis["error"]) == (False, False, "zwischenablage_nicht_gesetzt")
    assert tasten.gesendet == [("kopie", 10)]  # copied, checked, no key pressed


def test_a_field_that_hides_its_text_is_sent_but_marked_unchecked(tasten):
    tasten.fokus[:] = [_feld(readable=False), _feld(readable=False)]
    ergebnis = _tippe(tasten)
    assert (ergebnis["success"], ergebnis["sent"], ergebnis["arrived"]) == (True, True, None)


def test_the_plain_type_action_of_other_callers_is_unchanged(tasten):
    ergebnis = asyncio.run(tasten.mcp.handle_action("type", {"text": "abc"}))
    assert ergebnis == {"success": True, "action": "type", "text_length": 3}
    assert tasten.gesendet == [("kopie", 3), ("taste", ("ctrl", "v"))]


# ── Routes ───────────────────────────────────────────────────────────────────


def test_the_type_route_asks_for_a_checked_target(monkeypatch):
    seen = []

    async def recorder(action_type, params):
        seen.append((action_type, params))
        return {"success": False, "error": "kein_textziel", "sent": False}

    monkeypatch.setitem(mcp_bridge._handler_registry, "_action", {"fn": recorder, "status": "ready"})
    app = FastAPI()
    app.include_router(mcp_bridge.router, prefix="/api/mcp")
    body = TestClient(app).post("/api/mcp/type", json={"text": "Hallo"}).json()
    assert seen == [("type", {"text": "Hallo", "require_text_target": True})]
    assert body == {"success": False, "error": "kein_textziel", "sent": False}


def test_the_focus_route_never_returns_the_digest(monkeypatch):
    from agents.handoff import screen_description

    async def fokus():
        return _feld("geheimer-abdruck", 5)

    monkeypatch.setattr(screen_description, "handle_focused_element", fokus)
    app = FastAPI()
    app.include_router(mcp_bridge.router, prefix="/api/mcp")
    body = TestClient(app).get("/api/mcp/focus").json()
    assert body["is_text_target"] is True and body["length"] == 5 and "digest" not in body
