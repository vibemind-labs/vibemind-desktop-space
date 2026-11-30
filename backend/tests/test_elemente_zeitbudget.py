"""Der Gang durch den Fensterbaum hat ein Zeitbudget und laeuft nicht im Ereignis-Faden.

Fenster und Elemente sind nachgebaut; es wird kein echtes Fenster gelesen.
"""

import asyncio
import importlib.util
import threading
import time
from pathlib import Path

PFAD = Path(__file__).resolve().parents[1] / "moire_agents" / "agents" / "handoff" / "screen_description.py"


def _modul():
    spec = importlib.util.spec_from_file_location("screen_description_zeit", PFAD)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


class _Knoten:
    ClassName = ""
    AutomationId = ""
    IsEnabled = True
    IsKeyboardFocusable = True
    IsPassword = False

    def __init__(self, art="ButtonControl", name="Knopf", kinder=(), bremse=0.0, faeden=None):
        self.ControlTypeName = art
        self.Name = name
        self._kinder = list(kinder)
        self._bremse = bremse
        self._faeden = faeden

    def GetChildren(self):
        if self._faeden is not None:
            self._faeden.append(threading.current_thread())
        if self._bremse:
            time.sleep(self._bremse)
        return self._kinder

    def GetSelectionItemPattern(self):
        return None


class _Uia:
    """Nachbau von uiautomation: nur was der Gang braucht."""

    def __init__(self, wurzel):
        self.wurzel = wurzel
        self.com_faeden = []

    def GetForegroundControl(self):
        return self.wurzel

    def GetRootControl(self):
        return self.wurzel

    def ControlFromHandle(self, hwnd):
        return self.wurzel

    def UIAutomationInitializerInThread(self):
        aussen = self

        class _Com:
            def __enter__(self):
                aussen.com_faeden.append(threading.current_thread())

            def __exit__(self, *a):
                return False

        return _Com()


def _lauf(modul, uia, **mehr):
    modul._try_uia = lambda: uia
    return asyncio.run(modul.handle_list_actionable(**mehr))


def test_schneller_baum_kommt_ganz_und_nicht_aus_dem_ereignis_faden():
    modul = _modul()
    faeden = []
    wurzel = _Knoten("WindowControl", "Fenster", [_Knoten(name=f"Knopf {i}") for i in range(5)], faeden=faeden)
    uia = _Uia(wurzel)
    ergebnis = _lauf(modul, uia, max_elements=50)
    assert ergebnis["success"] is True
    assert (ergebnis["count"], ergebnis["visited"]) == (5, 6)
    assert sorted(e["name"] for e in ergebnis["elements"]) == [f"Knopf {i}" for i in range(5)]
    haupt = threading.main_thread()
    assert faeden and all(f is not haupt for f in faeden)  # der Baum wird im Arbeitsfaden gelesen
    assert uia.com_faeden and uia.com_faeden[0] is faeden[0]  # COM im selben Faden angemeldet


def test_zeitbudget_bricht_ab_und_liefert_keine_teilliste(monkeypatch):
    modul = _modul()
    monkeypatch.setenv(modul.ACTIONABLE_BUDGET_ENV, "1")
    # jeder Knoten braucht 0,3 s: nach rund 1 s ist Schluss, lange vor dem Ende des Baums
    kette = _Knoten(name="letzter")
    for i in range(30):
        kette = _Knoten(name=f"Knopf {i}", kinder=[kette], bremse=0.3)
    start = time.monotonic()
    ergebnis = _lauf(modul, _Uia(kette), max_elements=200)
    dauer = time.monotonic() - start
    assert ergebnis["success"] is False and ergebnis["timed_out"] is True
    assert "elements" not in ergebnis  # nie eine von der Zeit abgeschnittene Liste
    assert dauer < 3.5


def test_haengender_einzelaufruf_haelt_die_antwort_nicht_auf(monkeypatch):
    modul = _modul()
    monkeypatch.setenv(modul.ACTIONABLE_BUDGET_ENV, "1")
    wurzel = _Knoten("WindowControl", "Fenster", [_Knoten()], bremse=4.0)  # ein Aufruf blockiert 4 s

    async def beides():
        modul._try_uia = lambda: _Uia(wurzel)
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.05)
                ticks += 1

        t = asyncio.create_task(ticker())
        start = time.monotonic()
        ergebnis = await modul.handle_list_actionable()
        dauer = time.monotonic() - start
        t.cancel()
        return ergebnis, dauer, ticks

    ergebnis, dauer, ticks = asyncio.run(beides())
    assert ergebnis == {"success": False, "error": "time budget exceeded", "timed_out": True, "budget_s": 1.0}
    assert dauer < 3.6  # Budget 1 s plus 2 s Nachfrist, nicht die 4 s des haengenden Aufrufs
    assert ticks > 20  # der Ereignis-Faden lief waehrenddessen weiter


def test_budget_aus_der_umgebung_hat_grenzen(monkeypatch):
    modul = _modul()
    monkeypatch.delenv(modul.ACTIONABLE_BUDGET_ENV, raising=False)
    assert modul._actionable_budget() == 40.0
    for roh, erwartet in (("5", 5.0), ("0", 1.0), ("9999", 120.0), ("quatsch", 40.0)):
        monkeypatch.setenv(modul.ACTIONABLE_BUDGET_ENV, roh)
        assert modul._actionable_budget() == erwartet


def test_vorwaermen_liest_kein_fenster():
    modul = _modul()
    faeden = []
    wurzel = _Knoten("PaneControl", "Desktop", [_Knoten()], faeden=faeden)
    modul._try_uia = lambda: _Uia(wurzel)
    ergebnis = asyncio.run(modul.warm_up_uia())
    assert ergebnis["success"] is True and faeden == []  # nur die Wurzel geholt, kein Kind gelesen
    modul._try_uia = lambda: None
    assert asyncio.run(modul.warm_up_uia()) == {"success": False, "error": "uiautomation unavailable"}
