#!/usr/bin/env python3

import httpx
from steinapi import SteinAPI
from datetime import datetime
import argparse
import json
import logging
import re
import signal
import sys
import time

URL = "https://app.divera247.com/api/v2/"

# Divera-Status (FMS) -> Stein-Status
DIVERA_TO_STEIN = {
    1: 'semiready',
    2: 'ready',
    3: 'inuse',
    4: 'inuse',
    6: 'notready',
}

# Stein-Status -> Divera-Status (FMS)
STEIN_TO_DIVERA = {
    'ready': 2,
    'semiready': 1,
    'notready': 6,
    'inuse': 3,
    'maint': 6,
}

# Frühere gemeinsame Tabelle, für Skripte, die sie importieren
FMSSTEIN = {**DIVERA_TO_STEIN, **STEIN_TO_DIVERA}

# Accesskey von Divera steht in der URL; in keiner Log-Ausgabe zeigen
_ACCESSKEY_RE = re.compile(r"(accesskey=)[^&\s\"']+", re.IGNORECASE)


class MaskingFormatter(logging.Formatter):
    """Formatter, der Accesskeys in Meldungen und Tracebacks maskiert."""

    def format(self, record):
        return _ACCESSKEY_RE.sub(r"\1***", super().format(record))


def setup_logging(debug: bool = False) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(MaskingFormatter('%(asctime)s - %(levelname)s - %(message)s'))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    # httpx protokolliert jede Anfrage samt URL (und damit den Accesskey) auf INFO,
    # httpcore/h2/hpack auf DEBUG auch Header (Bearer-Token von Stein)
    for name in ('httpx', 'httpcore', 'h2', 'hpack'):
        logging.getLogger(name).setLevel(logging.WARNING)


def flat(text: str) -> str:
    """Divera speichert die Notiz einzeilig; Zeilenumbrüche (auch \\r\\n) werden zu Leerzeichen."""
    return text.replace('\r\n', ' ').replace('\r', ' ').replace('\n', ' ')


def same_status(fmsstatus, stein_status: str) -> bool:
    """Gleich, wenn eine der beiden Zuordnungen passt (z. B. Divera 4 und Stein 'inuse', Divera 6 und Stein 'maint')."""
    return STEIN_TO_DIVERA.get(stein_status) == fmsstatus or DIVERA_TO_STEIN.get(fmsstatus) == stein_status


def convertToUnixTs(string: str) -> int:
    # timestamp() beachtet eine Zeitzone im String; ohne Zeitzone gilt die lokale Zeit
    return int(datetime.fromisoformat(string).timestamp())


def load_config(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def getDataDivera(client: httpx.Client, accesskey: str) -> list:
    r = client.get(URL + "pull/vehicle-status", params={'accesskey': accesskey})
    r.raise_for_status()
    return r.json()['data']


def setDataDivera(client: httpx.Client, accesskey: str, id, data):
    status = STEIN_TO_DIVERA[data['status']]
    payload = {
        'status': status,
        'status_id': status
    }
    if 'comment' in data:
        payload.update({'status_note': flat(data['comment'])})

    logging.debug("Payload: %s" % str(payload))

    r = client.post(URL + "using-vehicles/set-status/" + str(id), params={'accesskey': accesskey}, json=payload)
    r.raise_for_status()
    return r.json()


def sync_vehicle(divera, accesskey, s, data_divera, data_stein, direction, dry_run) -> None:
    """Gleicht ein Fahrzeug ab. Fehler beim Schreiben lösen eine Exception aus."""
    # normalize comment to empty string
    if data_stein['comment'] is None:
        data_stein['comment'] = ''
    if data_divera.get('fmsstatus_note') is None:
        data_divera['fmsstatus_note'] = ''

    name = data_divera['name']
    if data_stein['status'] not in STEIN_TO_DIVERA:
        logging.warning("Fahrzeug %s übersprungen: Stein-Status '%s' ist unbekannt" % (name, data_stein['status']))
        return

    logging.debug("Fahrzeug %s: lastModified Stein '%s', fmsstatus_ts Divera %s" % (name, data_stein.get('lastModified'), data_divera.get('fmsstatus_ts')))

    if same_status(data_divera['fmsstatus'], data_stein['status']) and data_divera['fmsstatus_note'] == flat(data_stein['comment']):
        logging.info("Eintrag unverändert: Fahrzeug %s" % name)
        return

    details = "Fahrzeug %s, Status Divera %s, Status Stein %s, Text Divera '%s', Text Stein '%s'" % (name, data_divera['fmsstatus'], data_stein['status'], data_divera['fmsstatus_note'], data_stein['comment'])

    if direction == 'both':
        # in beide Richtungen, je nachdem wer da aktuellere Datum hat
        if not data_stein.get('lastModified') or not isinstance(data_divera.get('fmsstatus_ts'), int):
            logging.warning("Fahrzeug %s übersprungen: Zeitpunkt der letzten Änderung fehlt" % name)
            return
        to_divera = convertToUnixTs(data_stein['lastModified']) > data_divera['fmsstatus_ts']
        logging.info(("Neue Daten in Stein: " if to_divera else "Neue Daten in Divera: ") + details)
    elif direction == 'divera':
        # Überschreibe Daten in Divera
        to_divera = True
        logging.info("Überschreibe Daten in Divera: " + details)
    else:
        # Überschreibe Daten in Stein
        to_divera = False
        logging.info("Überschreibe Daten in Stein: " + details)

    if to_divera:
        if dry_run:
            logging.info("Testlauf: Divera nicht geändert")
            return
        setDataDivera(divera, accesskey, data_divera['id'], data_stein)
    else:
        stein_status = DIVERA_TO_STEIN.get(data_divera['fmsstatus'])
        if stein_status is None:
            logging.warning("Fahrzeug %s übersprungen: Divera-Status %s hat keine Entsprechung in Stein" % (name, data_divera['fmsstatus']))
            return
        if dry_run:
            logging.info("Testlauf: Stein nicht geändert")
            return
        payload = {
            'status': stein_status,
            'comment': data_divera['fmsstatus_note']
        }
        if not s.update_asset(data_stein['id'], payload):
            raise RuntimeError("Stein: Fahrzeug %s nicht aktualisiert" % name)


def sync_once(config: dict, direction: str = 'both', dry_run: bool = False) -> bool:
    """Ein Abgleich aller Fahrzeuge. Rückgabe False, wenn ein Fahrzeug nicht abgeglichen werden konnte."""
    accesskey = config['divera']['accesskey']
    ok = True
    with httpx.Client(http2=True) as divera:
        logging.info("Lese Daten von Divera")
        data = getDataDivera(divera, accesskey)
        assets_divera = {d['number']: d for d in data if d['number'] != ''}
        logging.debug("Assets in Divera: %s" % str(assets_divera))
        logging.info("Divera Daten geladen")

        logging.info("Lese Daten von Stein")
        s = SteinAPI(config['stein']['buname'], config['stein']['apikey'])
        try:
            data = s.get_assets()
            assets_stein = {d['name']: d for d in data if d['groupId'] in [1, 5]}
            logging.debug("Assets in Stein: %s" % str(assets_stein))
            logging.info("Stein Daten geladen")

            for k, data_stein in assets_stein.items():
                if k not in assets_divera:
                    continue
                try:
                    sync_vehicle(divera, accesskey, s, assets_divera[k], data_stein, direction, dry_run)
                except Exception as e:
                    ok = False
                    logging.error("Fahrzeug %s nicht abgeglichen: %s" % (k, e))
                    logging.debug("Details", exc_info=True)
        finally:
            s.close()
    return ok


def write_heartbeat(path: str) -> None:
    try:
        with open(path, 'w') as f:
            f.write("%d\n" % time.time())
    except OSError as e:
        logging.warning("Heartbeat-Datei %s nicht geschrieben: %s" % (path, e))


def run_once(args) -> bool:
    """Lädt die Konfiguration und gleicht einmal ab; Fehler werden protokolliert, nicht weitergereicht."""
    try:
        logging.info("Lade config file %s" % args.config)
        config = load_config(args.config)
        ok = sync_once(config, args.direction, args.dry_run)
    except Exception as e:
        logging.error("Lauf fehlgeschlagen: %s: %s" % (type(e).__name__, e))
        logging.debug("Details", exc_info=True)
        return False
    if ok and args.heartbeat_file:
        write_heartbeat(args.heartbeat_file)
    return ok


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='Divera sync', description="Synchronisiert Divera mit Stein.app")
    parser.add_argument("--config", "-c", default="config.json", help="Pfad zur Konfigdatei.")
    parser.add_argument("--debug", "-d", action='store_true', help="Debug Modus")
    parser.add_argument("--direction", choices=['divera', 'stein', 'both'], default='both', help="In welche Richtung soll synchronisiert werden? both ist default")
    parser.add_argument("--interval", type=int, metavar="MINUTEN", help="Dauerbetrieb: Abgleich alle MINUTEN Minuten wiederholen. Ohne Angabe genau ein Lauf.")
    parser.add_argument("--dry-run", action='store_true', help="Nur lesen und protokollieren, was geändert würde; nichts schreiben.")
    parser.add_argument("--heartbeat-file", metavar="PFAD", help="Nach jedem erfolgreichen Lauf die Uhrzeit in diese Datei schreiben (z. B. für einen Healthcheck).")
    args = parser.parse_args(argv)
    if args.interval is not None and args.interval < 1:
        parser.error("--interval muss mindestens 1 sein")

    setup_logging(args.debug)
    # SIGTERM (z. B. docker stop) beendet sauber, auch während des Wartens; als PID 1 im Container
    # würde Python das Signal ohne eigenen Handler ignorieren
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(0))
    logging.info("Python version: %s" % sys.version)
    if args.dry_run:
        logging.info("Testlauf: es wird nichts geschrieben")

    if args.interval is None:
        ok = run_once(args)
        # Optionaler Sleep am Ende (in Minuten), für Umgebungen, die den Container nach dem Ende neu starten
        try:
            sleep_minutes = load_config(args.config).get("sleep")
        except Exception:
            sleep_minutes = None
        if isinstance(sleep_minutes, int) and sleep_minutes > 0:
            logging.info(f"Sleep aktiviert: Warte {sleep_minutes} Minuten vor Beenden...")
            time.sleep(sleep_minutes * 60)
        return 0 if ok else 1

    logging.info("Dauerbetrieb: Abgleich alle %d Minuten; 'sleep' aus der Konfiguration wird nicht genutzt" % args.interval)
    while True:
        if not run_once(args):
            logging.warning("Lauf mit Fehlern beendet; nächster Versuch im regulären Abstand")
        logging.info("Nächster Lauf in %d Minuten" % args.interval)
        time.sleep(args.interval * 60)


if __name__ == "__main__":
    sys.exit(main())
