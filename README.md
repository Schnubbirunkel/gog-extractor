# GOG Extractor

Ein kleines Programm mit grafischer Oberfläche (Python + Tk) zum Entpacken von GOG-Installern unter Linux, ohne Wine und ohne den Installer auszuführen.

- **Windows-Installer** (`setup_*.exe` samt zugehöriger `.bin`-Dateien) werden mit [innoextract](https://constexpr.org/innoextract/) entpackt.
- **Linux-Installer** (`*.sh`) werden mit `unzip` entpackt.

## Funktionen

- Die Dateiauswahl startet im Download-Ordner (XDG, sonst `~/Downloads`)
- Mehrere Installer auswählen und nacheinander entpacken, auf Wunsch jeweils in einen eigenen Unterordner. Standardmäßig wird neben der jeweiligen Installer-Datei entpackt; wer selbst einen Zielordner wählt oder eintippt, behält diesen, bis er „Wieder neben der Installer-Datei entpacken“ anklickt
- **Prüfen**: testet, ob die Dateien vollständig und unbeschädigt sind
- **Inhalt anzeigen**: listet den Inhalt auf, ohne etwas zu entpacken
- Optionen:
  - `--gog`: entpackt auch die `.bin`-Teile und GOG-Galaxy-Daten
  - `--exclude-temp`: lässt temporäre Installer-Dateien weg
  - bei `.sh`-Dateien auf Wunsch nur die eigentlichen Spieldaten (`data/noarch/game`)
- Protokollfenster mit Live-Ausgabe, laufende Vorgänge lassen sich abbrechen
- Knopf zum Öffnen des Zielordners
- Helles und dunkles Theme: über „Design“ oben rechts zwischen „Wie System“ (Standard), „Hell“ und „Dunkel“ umschalten. Die Wahl wird in `~/.config/gog-extractor/config.json` gespeichert
- **Updater**: prüft beim Start (und über „Nach Updates suchen“), ob es einen neueren Release gibt. Das Paket wird geladen und per `pkexec pacman -U` installiert, das AppImage ersetzt sich selbst. Direkt aus dem Git-Checkout gestartet, öffnet sich stattdessen die Release-Seite
- Prüft beim Start, ob `innoextract` und `unzip` installiert sind, und nennt sonst den passenden `pacman`-Befehl

## Installation (Arch Linux)

```bash
git clone https://github.com/Schnubbirunkel/gog-extractor.git
cd gog-extractor
makepkg -si
```

Danach steht „GOG Extractor“ im Anwendungsmenü, oder du startest es im Terminal mit `gog-extractor`.

Deinstallieren:

```bash
sudo pacman -R gog-extractor
```

### Ohne Paket ausprobieren

```bash
sudo pacman -S --needed python tk innoextract unzip
python gog-extractor.py
```

## AppImage (andere Distributionen)

Jeder Release enthält zusätzlich `GOG_Extractor-<version>-x86_64.AppImage`. Python, Tk, innoextract und unzip sind darin enthalten, es muss also nichts installiert werden:

```bash
chmod +x GOG_Extractor-*-x86_64.AppImage
./GOG_Extractor-*-x86_64.AppImage
```

Selbst bauen (Ubuntu/Debian, braucht `patchelf`, `unzip` und `gh`): `appimage/build.sh`, das Ergebnis liegt in `dist/`.

## Hinweis zu mehrteiligen Windows-Installern

Bei Spielen mit mehreren Dateien (`setup_xyz.exe` plus `setup_xyz-1.bin` usw.) müssen alle Teile im selben Ordner liegen. Im Programm wählst du nur die `.exe` aus und lässt die Option `--gog` angehakt.

## Neue Version veröffentlichen

`pkgver` in der `PKGBUILD` erhöhen (und `pkgrel` auf `1` zurücksetzen) und das auf `main` bringen. Sobald der makepkg-Build durchläuft, legt GitHub Actions automatisch den Tag `v<pkgver>` und einen Release mit den Änderungen seit der letzten Version und dem AppImage an.

## Lizenz

[MIT](LICENSE)
