"""Prozessgebundene, exklusive Datei-Sperre.

Ersetzt eine Sperre nach Verzeichnis-mkdir-Muster, die bei einem Absturz
liegen bleibt und von Hand entfernt werden muss. Diese Sperre haengt am
Betriebssystem-Handle des haltenden Prozesses: stirbt der Prozess (auch
hart), gibt das Betriebssystem die Sperre automatisch frei - unabhaengig
vom Alter der Sperrdatei. Eine liegengebliebene Sperrdatei eines toten
Prozesses ist deshalb sofort wieder frei erwerbbar.

Vorbild: der exklusive Datei-Handle in scripts/Update-Auto.ps1
([System.IO.File]::Open($LockFile,'OpenOrCreate','Write','None')).

Die Sperrdatei bleibt nach dem Lauf ABSICHTLICH liegen (Codex R17-10) - siehe
`zielsperre`.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

if sys.platform == "win32":
    import msvcrt

    # Eigener Ordner an den Suchpfad: dieses Modul wird auch direkt importiert (Benchmark,
    # Abnahme-Prüfstand, Kindprozesse), nicht nur ueber codegraph.py - ohne diese Zeile
    # scheitert dort `import sicheres_loeschen` mit ModuleNotFoundError (selbst gemessen).
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import sicheres_loeschen
else:
    import fcntl

_PROZESSSTART = datetime.now(tz=timezone.utc).isoformat()
_LOGGER = logging.getLogger(__name__)

# Fehlernummern, mit denen der Sperraufruf einen fremden Halter meldet: `msvcrt.locking(LK_NBLCK)`
# liefert EACCES, `fcntl.flock(LOCK_NB)` EWOULDBLOCK/EAGAIN. Alles andere ist kein Halter.
_BELEGT_ERRNOS = frozenset({errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK})
_INHALT_MAX_BYTES = 4096


class SperreBelegt(RuntimeError):
    """Ein anderer, lebender Prozess haelt die Sperre."""


# Unter Windows erbt der Oeffnungsfehler von `sicheres_loeschen.BasisFehler`: codegraph.py faengt
# genau diese Klasse und meldet "Sperrdatei nicht verwendbar" (test_codegraph R17). Beide erben
# von OSError, fuer alle anderen Aufrufer aendert sich nichts.
_OEFFNUNGSFEHLER_BASIS = sicheres_loeschen.BasisFehler if sys.platform == "win32" else OSError


class SperrdateiUnzugaenglich(_OEFFNUNGSFEHLER_BASIS):
    """Die Sperrdatei liess sich nicht (sicher) oeffnen oder nicht sperren - KEIN lebender Halter.

    Codex F1 (Fix-Runde 2 auf eb5895d0): z.B. ein Verzeichnis am Sperrpfad, fehlende Rechte, eine
    Verknuepfung (POSIX `ELOOP` aus `O_NOFOLLOW`) oder ein zweiter Name auf fremde Daten. Unter
    Windows kommt jeder Oeffnungsfehler als `sicheres_loeschen.BasisFehler` - der erbt von `OSError`
    und wurde deshalb vor dem Fix ebenfalls als `SperreBelegt` gemeldet. Die Ursache haengt als
    `__cause__` an. Kein Retry: ein Oeffnungsfehler verschwindet nicht durch Warten.
    """


class _Belegt(Exception):
    """Intern: ein Versuch traf einen fremden Halter; traegt dessen Info fuer die Meldung."""

    def __init__(self, inhalt: str) -> None:
        super().__init__(inhalt)
        self.inhalt = inhalt


def _inhalt_lesen(fd: int) -> str:
    """Halter-Info ueber den EIGENEN, bereits sicher geoeffneten Deskriptor - nie ueber den Pfad, der
    einer Verknuepfung folgen koennte (Codex F1b). Unter Windows ist Byte 0 vom Halter gesperrt, das
    Lesen scheitert dort regelmaessig."""
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        roh = os.read(fd, _INHALT_MAX_BYTES)
    except OSError:
        return "(Inhalt nicht lesbar)"
    return roh.decode("utf-8", errors="replace").strip()


def _sperrdatei_oeffnen(sperrdatei: Path) -> int:
    """Oeffnet die Sperrdatei OHNE einer Verknuepfung zu folgen.

    Codex R17-1 (BESTAETIGT, selbst ausgefuehrt): ein blosses `os.open()` folgt einer
    Verknuepfung. Mit einem harten Link von der Sperrdatei auf
    `.obsidian/workspace.json` schrieb die Sperre ihre Prozessinfo IN die
    Obsidian-Einstellungen (gemessen, ohne Administratorrechte anlegbar). Unter Windows
    prueft `sicheres_loeschen.sperrdatei_oeffnen` das geoeffnete Objekt am Handle
    (Reparse-Point, Anzahl der Namen). Unter POSIX haelt `O_NOFOLLOW` nur symbolische
    Links ab; einen harten Link auf fremde Daten erkennt erst `st_nlink` am Deskriptor
    (Codex F2, Fix-Runde 2).
    """
    if sys.platform == "win32":
        return sicheres_loeschen.sperrdatei_oeffnen(sperrdatei)
    fd = os.open(str(sperrdatei), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        namen = os.fstat(fd).st_nlink
        if namen != 1:
            raise OSError(errno.EMLINK, f"Sperrdatei hat {namen} Namen (harter Link auf fremde Daten?)",
                          str(sperrdatei))
    except OSError:
        # Codex pc1: auch ein scheiterndes fstat (EIO) darf den Deskriptor nicht verlieren.
        os.close(fd)
        raise
    return fd


def _versuchen_zu_sperren(fd: int) -> None:
    if sys.platform == "win32":
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _entsperren(fd: int) -> None:
    os.lseek(fd, 0, os.SEEK_SET)
    if sys.platform == "win32":
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)


def _info_schreiben(fd: int) -> None:
    zeile = (
        f"pid={os.getpid()} start={_PROZESSSTART} "
        f"zeitstempel={datetime.now(tz=timezone.utc).isoformat()}\n"
    ).encode("utf-8")
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, zeile)
    os.ftruncate(fd, len(zeile))


def _erwerben(sperrdatei: Path) -> int:
    """Ein einzelner Erwerbsversuch: oeffnen und exklusiv sperren.

    Scheitert das Oeffnen -> `SperrdateiUnzugaenglich`. Meldet der Sperraufruf einen fremden
    Halter -> `_Belegt` mit dessen Info, gelesen am eigenen Deskriptor. Jeder andere Fehler
    des Sperraufrufs -> `SperrdateiUnzugaenglich`. Der Deskriptor wird in beiden Fehlerfaellen
    sofort geschlossen - sonst bliebe er bis zum naechsten Retry offen liegen.
    """
    try:
        fd = _sperrdatei_oeffnen(sperrdatei)
    except OSError as exc:
        raise SperrdateiUnzugaenglich(f"Sperrdatei nicht zu oeffnen: {sperrdatei} ({exc})") from exc
    try:
        _versuchen_zu_sperren(fd)
    except OSError as exc:
        inhalt = _inhalt_lesen(fd) if exc.errno in _BELEGT_ERRNOS else ""
        os.close(fd)
        if exc.errno in _BELEGT_ERRNOS:
            raise _Belegt(inhalt) from exc
        raise SperrdateiUnzugaenglich(f"Sperrdatei nicht zu sperren: {sperrdatei} ({exc})") from exc
    return fd


def _erwerben_mit_wartezeit(sperrdatei: Path, wartezeit: float) -> int:
    """Wiederholt NUR bei einem fremden Halter, alle 10 ms bis `wartezeit` verstrichen ist."""
    ende = time.monotonic() + wartezeit
    while True:
        try:
            return _erwerben(sperrdatei)
        except _Belegt as belegt:
            if wartezeit <= 0.0 or time.monotonic() >= ende:
                raise SperreBelegt(f"Sperre belegt: {sperrdatei}\n{belegt.inhalt}") from belegt.__cause__
            time.sleep(0.01)


def _freigeben(fd: int, sperrdatei: Path) -> None:
    """Entsperren und Schliessen, ohne je den Ausgang des Rumpfs umzudeuten (Codex F4).

    Ist der Rumpf fertig, darf ein Freigabefehler keinen Fehlschlag melden (R8-07: gespeichert
    ist gespeichert); ist der Rumpf gescheitert, darf er dessen Ausnahme nicht verdecken. Darum
    wird ein Freigabefehler in beiden Faellen protokolliert und nicht geworfen. Das Schliessen
    laeuft immer; mit dem letzten Handle gibt das Betriebssystem die Sperre ohnehin frei.
    """
    try:
        try:
            _entsperren(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        _LOGGER.warning("sperre_freigabe_gescheitert pfad=%s fehler=%s", sperrdatei, exc)


@contextlib.contextmanager
def zielsperre(sperrdatei: Path, wartezeit: float = 0.0):
    """Prozessgebundene, exklusive Sperre auf `sperrdatei`.

    Beim Betreten: Datei anlegen/oeffnen und exklusiv sperren. Haelt ein
    anderer, lebender Prozess sie, wird alle 10 ms neu versucht, bis
    `time.monotonic()` die `wartezeit` seit dem Eintritt ueberschreitet -
    danach `SperreBelegt` mit Pfad und der am eigenen Deskriptor gelesenen
    Halter-Info. Scheitert dagegen das Oeffnen selbst (Verzeichnis am
    Sperrpfad, Rechte, Verknuepfung, harter Link), kommt sofort und ohne
    Retry `SperrdateiUnzugaenglich` (Codex F1). `wartezeit=0.0` (Default)
    verhaelt sich exakt wie zuvor: genau ein Versuch, kein Warten (ADR 0022
    Nachtrag policy_core, 2026-09-22; bestehende Aufrufer ohne `wartezeit`
    bleiben unveraendert). Im Erfolgsfall werden Prozesskennung, Start-
    zeitpunkt und ein ISO-Zeitstempel hineingeschrieben (rein informativ
    fuer Menschen, NIE Grundlage einer Entscheidung).

    Ausdruecklich NICHT geprueft: das Alter der Sperrdatei. Eine liegen-
    gebliebene Sperre eines toten Prozesses ist frei, weil das Betriebs-
    system das Handle beim Prozessende geschlossen hat - nicht weil sie
    alt ist. Ein lebender Parallellauf bleibt dadurch zuverlaessig
    ausgeschlossen.

    Die Datei wird beim Verlassen NICHT entfernt (Codex R17-10, statisch
    hergeleitet fuer den POSIX-Zweig, hier nicht ausfuehrbar): loescht A den
    Namen, waehrend B bereits eine Sperre auf demselben Dateiobjekt haelt,
    kann C unter demselben Namen eine NEUE Datei anlegen und ebenfalls
    sperren - B und C liefen dann gleichzeitig. Eine dauerhaft bestehende,
    punktbenannte Sperrdatei im ohnehin ignorierten Ausgabeordner ist der
    kleinere Preis. Freigegeben wird nur die Betriebssystemsperre.

    Codex R17-9 (BESTAETIGT, selbst ausgefuehrt): das Schreiben der Info stand
    frueher AUSSERHALB des freigebenden `try` - scheiterte es, blieb der
    Deskriptor offen und die Sperre im selben Prozess belegt (gemessen: der
    zweite Erwerb meldete danach 'belegt'). Jetzt umschliesst ein aeusseres
    `finally` alles ab dem erfolgreichen Oeffnen; ein Fehler beim Freigeben
    wird protokolliert, nie geworfen (`_freigeben`, Codex F4).
    """
    fd = _erwerben_mit_wartezeit(sperrdatei, wartezeit)
    try:
        _info_schreiben(fd)
        yield
    finally:
        _freigeben(fd, sperrdatei)
