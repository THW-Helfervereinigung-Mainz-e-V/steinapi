# steinapi
Ziel des Projekt ist die synchronisierung zwischen Stein.APP und Divera 24/7.

## Systemumgebug
Der Code wurde auf Debian Linux 12 (Bookworm) und macOS getestet. Zusätzlich zur Standard-Python-Installation wird das httpx-Paket mit HTTP/2 support genutzt. Benötigt wird Python 3.11 oder neuer.

### Installation mit pip
Die getesteten Versionen stehen in `requirements.txt`:
```shell
python3 -m venv .venv
source .venv/bin/activate
pip3 install -r requirements.txt
```

### Installation unter Debian
```shell
apt install python3-httpx python3-h2
```

### Installation auf macOS
Ausgangslage: Python3 per Homebrew installiert
```shell
python3 -m venv .venv
source .venv/bin/activate
pip3 install "httpx[http2]"
```

## Einrichtung
1. Vorab: Zunächst werden je ein Nutzer in Stein.APP und Divera 24/7 benötigt.
    1. Divera 24/7: Im Menüpunkt Verwaltung -> Schnittstellen -> System-Benutzer muss ein neuer System-Benutzer angelegt werden. Der dabei generierte Accesskey wird gleich benötigt.
    1. Stein.APP: Es wird ein "techuser" benötigt. Also einen neuen Nutzer mit dem Häckchen "Für Nutzung über API".
1. Damit die Fahrzeuge in Stein denen in Divera 24/7 zugeordnet werden können, wird das Feld Kennzeichen genutzt. Daher müssen sowohl in Stein als auch in Divera 24/7 die Kennzeichen gepflegt und identisch sein. 
1. Kopiere config.json.sample nach config.json
1. Editieren von config.json
    1. Divera: Unter "accesskey" den vorher generierten Accesskey eintragen.
    1. Stein: Hier den API KEy des angelegten Benutzers eintragen. Unter "buname" wird die ID der Organisationseinheit eingetragen. Dies ist der Name des OVs ohne Dienststellenkürzel. Also "671" für OV Siegburg. Die ID des eigenen OV kann man leicht über die URL auf der Stein Webseite in Erfahrung bringen, wenn man zur eigenen Organisationseinheit navigiert. Beim Beispiel OV Siegburg wäre dies https://stein.app/dashboard/bu/671/
1. Anschließend das script divera.py aufrufen. 

## Aufruf
Ohne weitere Optionen gleicht `divera.py` einmal ab und beendet sich, z. B. für einen Aufruf per cron. Exit-Code 0 bei Erfolg, 1 bei einem Fehler.

| Option | Wirkung |
| --- | --- |
| `--config`, `-c` | Pfad zur Konfigdatei, Standard `config.json` |
| `--direction` | `both` (Standard, die jüngere Änderung gewinnt), `divera` (Stein → Divera) oder `stein` (Divera → Stein) |
| `--interval MINUTEN` | Dauerbetrieb: wiederholt den Abgleich alle `MINUTEN` Minuten, bis der Prozess beendet wird. Ein fehlgeschlagener Lauf beendet den Prozess nicht; der nächste Versuch folgt im regulären Abstand. Die Konfigdatei wird bei jedem Lauf neu gelesen |
| `--dry-run` | liest beide Seiten und protokolliert, was geändert würde, schreibt aber nichts |
| `--heartbeat-file PFAD` | schreibt nach jedem erfolgreichen Lauf die Uhrzeit in die Datei, z. B. für einen Healthcheck |
| `--debug`, `-d` | ausführliche Ausgabe |

Bitte kein kürzeres Intervall als nötig wählen; 10 bis 15 Minuten reichen im Normalfall (siehe Issue #4 im Ursprungsprojekt). Der Accesskey von Divera wird in der Log-Ausgabe maskiert.

Proxy: Beide Verbindungen beachten die Umgebungsvariablen `HTTPS_PROXY` und `NO_PROXY` (httpx). Ist Stein.APP vom eigenen Server aus nicht erreichbar, z. B. wegen einer Sperre nach Land, lässt sich nur Stein über einen Proxy leiten: `HTTPS_PROXY=http://<proxy>:<port>` und `NO_PROXY=divera247.com`. Der Proxy muss `CONNECT` beherrschen; die Verbindung zu Stein bleibt bis zum Ziel verschlüsselt.

Der Wert `sleep` in der `config.json` (Minuten) gilt nur ohne `--interval`: Das Skript wartet nach dem Lauf so lange, bevor es sich beendet. Das war für Umgebungen gedacht, die den Container nach dem Ende sofort neu starten; dafür ist `--interval` jetzt der bessere Weg.

## Docker
Das Image läuft ohne root, mit UID/GID 65532. Die `config.json` enthält Zugangsdaten; am besten gehört sie dieser UID und ist nur für sie lesbar:
```shell
chown 65532:65532 config/config.json
chmod 600 config/config.json
```
Alternativ den Container mit einer eigenen UID starten (`--user`, in Compose `user:`), der die Datei gehört.

Einmaliger Lauf:
```shell
docker build -t steinapi .
docker run --rm -v ./config:/app/config:ro steinapi --config /app/config/config.json --direction divera
```

Dauerbetrieb mit Docker Compose: siehe `docker-compose.yml` (Abgleich alle 15 Minuten, schreibgeschütztes Dateisystem, Healthcheck). Ein Fahrzeug, das nicht abgeglichen werden kann, macht den Lauf fehlerhaft: Der Heartbeat bleibt aus, bis es wieder klappt. Fahrzeuge mit unbekanntem Status oder ohne Zeitpunkt der letzten Änderung werden mit Warnung übersprungen und zählen nicht als Fehler.

Das Basis-Image lässt sich beim Bau festlegen, z. B. mit Digest: `docker build --build-arg PYTHON_IMAGE=python:3.13-slim@sha256:<digest> -t steinapi .`

## Tests
```shell
python3 -m unittest discover -s tests
```

# Hinweis
Das Projekt habe ich in meiner Freizeit für unseren OV geschrieben. Aufgrund der Nachfrage habe ich es dann auf GitHub veröffentlicht. Sämtlicher Code versteht sich ohne irgendwelche Haftung. Falls Fehler gefunden werden, gerne im Bugtracker melden. Ich freue mich auch über merge requests :)
