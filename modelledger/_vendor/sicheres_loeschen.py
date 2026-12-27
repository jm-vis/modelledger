"""Handle-basiertes sicheres Loeschen unter Windows (TOCTOU-sicher).

Unter Windows ist ein Pfad-basiertes `os.unlink(pfad)` angreifbar: zwischen der
Pruefung ("ist das meine Datei mit diesen Bytes?") und dem Loeschen kann jemand
den Pfad auf ein anderes Objekt umbiegen (Junction, Umbenennen des Elternordners).
Dieses Modul schliesst die Luecke, indem Oeffnen, Pruefen und Loeschen dasselbe
Datei-Handle benutzen - der Pfad wird nur EINMAL aufgeloest.

Windows-spezifisch. Auf anderen Plattformen bleibt der Import unschaedlich; die
Funktionen liefern dann definierte Fehlerwerte statt eines Absturzes.
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import os
import sys
from pathlib import Path
from typing import Iterator, Optional

_IST_WINDOWS = sys.platform == "win32"

if _IST_WINDOWS:
    import msvcrt
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    GENERIC_READ = 0x80000000
    DELETE = 0x00010000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    OPEN_ALWAYS = 4
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
    FILE_DISPOSITION_INFO = 4
    ERROR_FILE_NOT_FOUND = 2
    ERROR_PATH_NOT_FOUND = 3
    ERROR_SHARING_VIOLATION = 32
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.WriteFile.restype = wintypes.BOOL
    _kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    _kernel32.SetEndOfFile.restype = wintypes.BOOL
    _kernel32.SetEndOfFile.argtypes = [wintypes.HANDLE]
    _kernel32.SetFilePointerEx.restype = wintypes.BOOL
    _kernel32.SetFilePointerEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_longlong,
        ctypes.POINTER(ctypes.c_longlong),
        wintypes.DWORD,
    ]
    _kernel32.ReadFile.restype = wintypes.BOOL
    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    _kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
    _kernel32.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]

    class _ByHandleFileInformation(ctypes.Structure):
        """Minimalausschnitt von BY_HANDLE_FILE_INFORMATION - nur die Attribute."""

        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    _kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
    _kernel32.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_ByHandleFileInformation),
    ]

    class _FileDispositionInfo(ctypes.Structure):
        _fields_ = [("DeleteFile", wintypes.BOOLEAN)]


class BasisFehler(OSError):
    """Basisverzeichnis konnte nicht gesichert geoeffnet werden."""


def _oeffnen(pfad: Path, zugriff: int, teilen: int, flags: int):
    """Oeffnet `pfad` roh via CreateFileW. Liefert das Handle oder None bei Fehler."""
    handle = _kernel32.CreateFileW(
        str(pfad), zugriff, teilen, None, OPEN_EXISTING, flags, None
    )
    if handle == INVALID_HANDLE_VALUE:
        return None
    return handle


def _dateiinfo(handle) -> "_ByHandleFileInformation":
    """BY_HANDLE_FILE_INFORMATION ueber das offene Handle.

    Codex R17-12 (BESTAETIGT, selbst ausgefuehrt): frueher lieferte die Reparse-Pruefung
    bei einem API-Fehler `False` - aus 'nicht pruefbar' wurde damit 'keine Verknuepfung',
    und `basis_sperren` liess den Kontext auf einer Junction betreten (gemessen mit einer
    absichtlich fehlschlagenden GetFileInformationByHandle). Jetzt schlaegt ein Fehler
    durch, statt als Freigabe zu gelten."""
    info = _ByHandleFileInformation()
    if not _kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise OSError(f"GetFileInformationByHandle fehlgeschlagen: {ctypes.get_last_error()}")
    return info


def _ist_reparse_point(handle) -> bool:
    """Prueft ueber das offene Handle, ob das Objekt ein Reparse-Point ist.
    Wirft `OSError`, wenn sich das nicht feststellen laesst (siehe `_dateiinfo`)."""
    return bool(_dateiinfo(handle).dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT)


def dateinummer_ueber_handle(handle) -> int:
    """Dateinummer (NTFS-Dateiindex) des GEOEFFNETEN Objekts. Damit laesst sich ein vor
    dem Oeffnen untergeschobenes Objekt am Handle selbst erkennen, nicht nur am Pfad
    (Codex R17-6).

    Selbst gemessen: dieser Wert stimmt mit `Path.stat().st_ino` ueberein, die
    Datentraegerkennung dagegen NICHT - Python liefert unter Windows als `st_dev` eine
    64-Bit-Kennung, `BY_HANDLE_FILE_INFORMATION` eine 32-Bit-Seriennummer (gemessen:
    15333077660071413032 gegenueber 3389572392 bei identischer Dateinummer). Verglichen
    wird deshalb allein die Dateinummer. Das genuegt hier, weil der Ausweichordner durch
    ein Umbenennen INNERHALB desselben Elternordners entsteht - der Datentraeger ist
    dadurch festgelegt. Weichen die Werte auf einem Dateisystem doch einmal ab, faellt
    die Pruefung auf die sichere Seite: es wird nichts geloescht."""
    info = _dateiinfo(handle)
    return (info.nFileIndexHigh << 32) | info.nFileIndexLow


def _sha1_ueber_handle(handle) -> str:
    """Liest den Inhalt blockweise ueber `handle` und bildet den sha1-Hexdigest."""
    hasher = hashlib.sha1()
    puffer = ctypes.create_string_buffer(65536)
    gelesen = wintypes.DWORD(0)
    while True:
        erfolg = _kernel32.ReadFile(
            handle, puffer, len(puffer), ctypes.byref(gelesen), None
        )
        if not erfolg:
            raise OSError(f"ReadFile fehlgeschlagen: {ctypes.get_last_error()}")
        if gelesen.value == 0:
            break
        hasher.update(puffer.raw[: gelesen.value])
    return hasher.hexdigest()


def _fehlercode_zu_status(fehlercode: int) -> str:
    """Bildet einen Win32-Fehlercode auf einen der definierten Rueckgabewerte ab."""
    if fehlercode in (ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND):
        return "verschwunden"
    if fehlercode == ERROR_SHARING_VIOLATION:
        return "belegt"
    return "fehler"


def _pruefen_und_loeschen_ueber_handle(handle, erwarteter_fingerabdruck: str) -> str:
    """Fuehrt Reparse-Pruefung, Fingerabdruck-Vergleich und Loeschung auf
    demselben Handle aus."""
    if _ist_reparse_point(handle):
        return "verknuepfung"
    tatsaechlich = _sha1_ueber_handle(handle)
    if tatsaechlich != erwarteter_fingerabdruck.lower():
        return "geaendert"
    disposition = _FileDispositionInfo(DeleteFile=True)
    erfolg = _kernel32.SetFileInformationByHandle(
        handle, FILE_DISPOSITION_INFO, ctypes.byref(disposition), ctypes.sizeof(disposition)
    )
    if not erfolg:
        return _fehlercode_zu_status(ctypes.get_last_error())
    return "geloescht"


def pruefen_und_loeschen(datei: Path, erwarteter_fingerabdruck: str) -> str:
    """Oeffnet `datei` einmal, prueft Reparse-Status und Fingerabdruck und
    loescht nur bei Uebereinstimmung - alles ueber dasselbe Handle. Wirft nie."""
    if not _IST_WINDOWS:
        return "fehler"
    handle = _oeffnen(
        datei,
        GENERIC_READ | DELETE,
        FILE_SHARE_READ,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS,
    )
    if handle is None:
        return _fehlercode_zu_status(ctypes.get_last_error())
    try:
        return _pruefen_und_loeschen_ueber_handle(handle, erwarteter_fingerabdruck)
    except OSError:
        return "fehler"
    finally:
        _kernel32.CloseHandle(handle)


def fingerabdruck_ueber_handle(datei: Path) -> Optional[str]:
    """sha1-Hexdigest des Inhalts, gelesen ueber ein frisches Handle.
    None bei jedem Fehler (auch bei Reparse-Points)."""
    if not _IST_WINDOWS:
        return None
    handle = _oeffnen(
        datei,
        GENERIC_READ,
        FILE_SHARE_READ,
        FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS,
    )
    if handle is None:
        return None
    try:
        if _ist_reparse_point(handle):
            return None
        return _sha1_ueber_handle(handle)
    except OSError:
        return None
    finally:
        _kernel32.CloseHandle(handle)


class Basis:
    """Das WAEHREND des Aufraeumens gehaltene Verzeichnishandle.

    Alles, was die Identitaet dieses Verzeichnisses betrifft, laeuft ueber DIESES Handle -
    nie erneut ueber den Pfad. Der Pfad kann nach dem Oeffnen auf etwas anderes zeigen;
    das Handle nicht."""

    def __init__(self, handle, verzeichnis: Path, dateinummer: int):
        self._handle = handle
        self.verzeichnis = verzeichnis
        self.dateinummer = dateinummer

    def loeschen_vormerken(self) -> None:
        """Markiert das GEOEFFNETE Verzeichnis ueber dasselbe Handle zur Loeschung; das
        Betriebssystem entfernt es beim Schliessen (es muss dann leer sein).

        Codex R17-11 (BESTAETIGT, selbst ausgefuehrt): frueher lief am Ende ein
        `alt.rmdir()` ueber den PFAD, NACHDEM das Handle bereits geschlossen war. Ein in
        genau diesem Fenster untergeschobener fremder Leerordner wurde dadurch entfernt
        (gemessen). Ueber das Handle kann das nicht mehr passieren."""
        disposition = _FileDispositionInfo(DeleteFile=True)
        erfolg = _kernel32.SetFileInformationByHandle(
            self._handle, FILE_DISPOSITION_INFO, ctypes.byref(disposition),
            ctypes.sizeof(disposition)
        )
        if not erfolg:
            raise OSError(f"Verzeichnis konnte nicht zur Loeschung vorgemerkt werden: "
                          f"{ctypes.get_last_error()}")


@contextlib.contextmanager
def basis_sperren(verzeichnis: Path,
                  erwartete_dateinummer: int | None = None) -> Iterator[Basis]:
    """Haelt `verzeichnis` als Verzeichnishandle offen (ohne FILE_SHARE_DELETE),
    so dass es waehrend des Kontexts nicht umbenannt, geloescht oder ersetzt
    werden kann. Wirft `BasisFehler`, wenn das Oeffnen scheitert, das Verzeichnis
    selbst ein Reparse-Point ist oder - wenn `erwartete_kennung` angegeben ist -
    das GEOEFFNETE Objekt nicht das erwartete ist.

    Codex R17-6 (BESTAETIGT, selbst ausgefuehrt): ohne die Kennungspruefung schuetzt das
    Handle erst AB dem Oeffnen. Ein VORHER am selben Pfad untergeschobener, byte-gleicher
    Fremdordner wurde vollstaendig geloescht (gemessen). Die Kennung stammt aus dem
    Moment des Umbenennens und wird hier am Handle selbst geprueft, nicht am Pfad."""
    if not _IST_WINDOWS:
        raise BasisFehler("basis_sperren erfordert Windows")
    handle = _oeffnen(
        verzeichnis,
        # DELETE gehoert in die ZUGRIFFSmaske (nicht in den Freigabemodus): nur damit kann
        # `Basis.loeschen_vormerken` das leere Verzeichnis ueber DIESES Handle entfernen.
        # FILE_SHARE_DELETE bleibt weiterhin AUSSEN vor - andere duerfen es nicht ersetzen.
        GENERIC_READ | DELETE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,
    )
    if handle is None:
        fehlercode = ctypes.get_last_error()
        raise BasisFehler(
            f"Kann Basisverzeichnis nicht gesichert oeffnen ({verzeichnis}): "
            f"Fehler {fehlercode}"
        )
    try:
        try:
            if _ist_reparse_point(handle):
                raise BasisFehler(f"Basisverzeichnis ist ein Reparse-Point: {verzeichnis}")
            nummer = dateinummer_ueber_handle(handle)
        except OSError as exc:
            if isinstance(exc, BasisFehler):
                raise
            raise BasisFehler(f"Basisverzeichnis nicht pruefbar ({verzeichnis}): {exc}") from exc
        if erwartete_dateinummer is not None and nummer != erwartete_dateinummer:
            raise BasisFehler(
                f"Basisverzeichnis wurde ausgetauscht ({verzeichnis}): erwartet "
                f"Dateinummer {erwartete_dateinummer}, geoeffnet {nummer}"
            )
        yield Basis(handle, verzeichnis, nummer)
    finally:
        _kernel32.CloseHandle(handle)


def sperrdatei_oeffnen(pfad: Path) -> int:
    """Oeffnet (oder erzeugt) die Sperrdatei und liefert einen C-Dateideskriptor darauf.

    Codex R17-1 (BESTAETIGT, selbst ausgefuehrt): ein blosses `os.open()` folgt einer
    Verknuepfung. Mit einem harten Link von `.codegraph__lock` auf
    `.obsidian/workspace.json` - unter Windows OHNE Administratorrechte anlegbar -
    ueberschrieb die Sperrinformation die Obsidian-Einstellungen (gemessen). Deshalb:
    Oeffnen OHNE Verknuepfungsaufloesung, danach am HANDLE pruefen, dass es weder ein
    Reparse-Point ist noch ein zweiter Name auf dieselben Daten zeigt. Erst dann wird
    ueberhaupt geschrieben."""
    if not _IST_WINDOWS:
        raise BasisFehler("sperrdatei_oeffnen erfordert Windows")
    handle = _kernel32.CreateFileW(
        str(pfad), GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_ALWAYS,
        FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise BasisFehler(f"Sperrdatei nicht zu oeffnen ({pfad}): Fehler "
                          f"{ctypes.get_last_error()}")
    try:
        info = _dateiinfo(handle)
    except OSError as exc:
        _kernel32.CloseHandle(handle)
        raise BasisFehler(f"Sperrdatei nicht pruefbar ({pfad}): {exc}") from exc
    if info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
        _kernel32.CloseHandle(handle)
        raise BasisFehler(f"Sperrdatei ist eine Verknuepfung: {pfad}")
    if info.nNumberOfLinks != 1:
        _kernel32.CloseHandle(handle)
        raise BasisFehler(f"Sperrdatei hat {info.nNumberOfLinks} Namen (harter Link auf "
                          f"fremde Daten?): {pfad}")
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDWR)
    except OSError:
        # Codex F3 (Fix-Runde 2): ohne CRT-Deskriptor bliebe das Win32-Handle offen, jeder Retry
        # der Sperre oeffnete ein weiteres.
        _kernel32.CloseHandle(handle)
        raise


class ExklusiveDatei:
    """Eine Datei, die fuer die Dauer des Kontexts nur von uns beschrieben werden kann."""

    def __init__(self, handle, pfad: Path):
        self._handle = handle
        self.pfad = pfad

    def lesen(self) -> bytes:
        _zeiger_auf_null(self._handle)
        return _alles_lesen(self._handle)

    def ersetzen(self, daten: bytes) -> None:
        """Setzt den Inhalt auf `daten`. Die Bytes muessen FERTIG uebergeben werden -
        gekuerzt wird erst unmittelbar vor dem Schreiben.

        Codex R17-3 (BESTAETIGT, selbst ausgefuehrt): frueher lief das ueber
        `Path.write_text()`. Das oeffnet mit Trunkierung und kodiert erst DANACH - ein
        Fehler beim Kodieren oder Schreiben hinterliess eine 0 Byte grosse `graph.json`
        samt verlorener fremder Schluessel, waehrend die Meldung behauptete, die
        Einstellungen blieben unangetastet (gemessen: 0 statt 78 Bytes)."""
        _zeiger_auf_null(self._handle)
        geschrieben = wintypes.DWORD(0)
        rest = daten
        while rest:
            if not _kernel32.WriteFile(self._handle, rest, len(rest),
                                       ctypes.byref(geschrieben), None):
                raise OSError(f"WriteFile fehlgeschlagen: {ctypes.get_last_error()}")
            if geschrieben.value == 0:
                raise OSError("WriteFile schrieb 0 Bytes")
            rest = rest[geschrieben.value:]
        if not _kernel32.SetEndOfFile(self._handle):
            raise OSError(f"SetEndOfFile fehlgeschlagen: {ctypes.get_last_error()}")


def _zeiger_auf_null(handle) -> None:
    if not _kernel32.SetFilePointerEx(handle, 0, None, 0):
        raise OSError(f"SetFilePointerEx fehlgeschlagen: {ctypes.get_last_error()}")


def _alles_lesen(handle) -> bytes:
    puffer = ctypes.create_string_buffer(65536)
    gelesen = wintypes.DWORD(0)
    teile: list[bytes] = []
    while True:
        if not _kernel32.ReadFile(handle, puffer, len(puffer), ctypes.byref(gelesen), None):
            raise OSError(f"ReadFile fehlgeschlagen: {ctypes.get_last_error()}")
        if gelesen.value == 0:
            return b"".join(teile)
        teile.append(puffer.raw[: gelesen.value])


@contextlib.contextmanager
def exklusiv_aendern(pfad: Path) -> Iterator[ExklusiveDatei]:
    """Oeffnet `pfad` (legt sie bei Bedarf an) so, dass WAEHREND des Kontexts kein
    anderer Prozess sie beschreiben oder loeschen kann - Lesen bleibt erlaubt.

    Codex R17-2 (BESTAETIGT, selbst ausgefuehrt): der Legendenschritt verglich vorher die
    Bytes und schrieb danach ueber einen NEUEN Pfadzugriff. Eine fremde Aenderung in
    diesem Fenster wurde unbemerkt ueberschrieben (gemessen). Vergleich, Auswertung und
    Schreiben laufen jetzt ueber DASSELBE Handle; ein fremder Schreiber, der die Datei
    bereits haelt, laesst das Oeffnen scheitern - dann wird gar nichts angefasst.

    Wirft `OSError` (bzw. `BasisFehler`), wenn das nicht moeglich ist."""
    if not _IST_WINDOWS:
        raise BasisFehler("exklusiv_aendern erfordert Windows")
    handle = _kernel32.CreateFileW(
        str(pfad), GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ, None, OPEN_ALWAYS,
        FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise BasisFehler(f"Datei nicht exklusiv zu oeffnen ({pfad}): Fehler "
                          f"{ctypes.get_last_error()}")
    try:
        if _ist_reparse_point(handle):
            raise BasisFehler(f"Datei ist eine Verknuepfung: {pfad}")
        yield ExklusiveDatei(handle, pfad)
    finally:
        _kernel32.CloseHandle(handle)
