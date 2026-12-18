import io
import json
import logging
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import divera  # noqa: E402

TS_STEIN_NEU = '2026-01-01T12:00:00+00:00'
TS_ALT = int(datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc).timestamp())
TS_NEU = int(datetime(2026, 1, 1, 13, 0, tzinfo=timezone.utc).timestamp())


def fahrzeug_divera(status=2, note='', ts=TS_ALT):
    return {'id': 7, 'name': 'Fahrzeug A', 'number': 'XX-1234', 'fmsstatus': status,
            'fmsstatus_note': note, 'fmsstatus_ts': ts}


def fahrzeug_stein(status='ready', comment='', modified=TS_STEIN_NEU):
    return {'id': 70, 'name': 'XX-1234', 'groupId': 1, 'status': status, 'comment': comment,
            'lastModified': modified}


class ZeitstempelTest(unittest.TestCase):
    def test_zeitzone_wird_beachtet(self):
        erwartet = int(datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(divera.convertToUnixTs('2026-01-01T12:00:00+00:00'), erwartet)
        self.assertEqual(divera.convertToUnixTs('2026-01-01T12:00:00Z'), erwartet)
        self.assertEqual(divera.convertToUnixTs('2026-01-01T13:00:00+01:00'), erwartet)


class FahrzeugTest(unittest.TestCase):
    def setUp(self):
        self.client = mock.Mock()
        self.stein = mock.Mock()
        self.stein.update_asset.return_value = True

    def sync(self, d, s, direction='both', dry_run=False):
        divera.sync_vehicle(self.client, 'KEY', self.stein, d, s, direction, dry_run)

    def test_unveraendert_schreibt_nichts(self):
        self.sync(fahrzeug_divera(status=2), fahrzeug_stein(status='ready'))
        self.client.post.assert_not_called()
        self.stein.update_asset.assert_not_called()

    def test_stein_neuer_schreibt_divera(self):
        self.sync(fahrzeug_divera(status=2, ts=TS_ALT), fahrzeug_stein(status='inuse', comment='a\nb'))
        self.client.post.assert_called_once()
        args, kwargs = self.client.post.call_args
        self.assertTrue(args[0].endswith('using-vehicles/set-status/7'))
        self.assertEqual(kwargs['params'], {'accesskey': 'KEY'})
        self.assertEqual(kwargs['json'], {'status': 3, 'status_id': 3, 'status_note': 'a b'})
        self.stein.update_asset.assert_not_called()

    def test_divera_neuer_schreibt_stein(self):
        self.sync(fahrzeug_divera(status=6, note='Werkstatt', ts=TS_NEU), fahrzeug_stein(status='ready'))
        self.stein.update_asset.assert_called_once_with(70, {'status': 'notready', 'comment': 'Werkstatt'})
        self.client.post.assert_not_called()

    def test_unbekannter_divera_status_wird_uebersprungen(self):
        with self.assertLogs(level='WARNING'):
            self.sync(fahrzeug_divera(status=5, ts=TS_NEU), fahrzeug_stein(status='ready'))
        self.stein.update_asset.assert_not_called()
        self.client.post.assert_not_called()

    def test_unbekannter_stein_status_wird_uebersprungen(self):
        with self.assertLogs(level='WARNING'):
            self.sync(fahrzeug_divera(status=2), fahrzeug_stein(status='neu'))
        self.stein.update_asset.assert_not_called()
        self.client.post.assert_not_called()

    def test_testlauf_schreibt_nichts(self):
        self.sync(fahrzeug_divera(status=2, ts=TS_ALT), fahrzeug_stein(status='inuse'), dry_run=True)
        self.sync(fahrzeug_divera(status=6, ts=TS_NEU), fahrzeug_stein(status='ready'), dry_run=True)
        self.client.post.assert_not_called()
        self.stein.update_asset.assert_not_called()

    def test_richtung_stein(self):
        self.sync(fahrzeug_divera(status=3, ts=TS_ALT), fahrzeug_stein(status='ready'), direction='stein')
        self.stein.update_asset.assert_called_once_with(70, {'status': 'inuse', 'comment': ''})

    def test_fms4_und_wartung_bleiben_erhalten(self):
        self.sync(fahrzeug_divera(status=4, ts=TS_NEU), fahrzeug_stein(status='inuse'))
        self.sync(fahrzeug_divera(status=6, ts=TS_NEU), fahrzeug_stein(status='maint'))
        self.client.post.assert_not_called()
        self.stein.update_asset.assert_not_called()

    def test_mehrzeiliger_stein_kommentar_gilt_als_gleich(self):
        self.sync(fahrzeug_divera(status=2, note='a b c', ts=TS_NEU), fahrzeug_stein(comment='a\r\nb\nc'))
        self.client.post.assert_not_called()
        self.stein.update_asset.assert_not_called()

    def test_fehlender_zeitstempel_wird_uebersprungen(self):
        with self.assertLogs(level='WARNING'):
            self.sync(fahrzeug_divera(status=6, ts=None), fahrzeug_stein(status='ready'))
        with self.assertLogs(level='WARNING'):
            self.sync(fahrzeug_divera(status=6, ts=TS_NEU), fahrzeug_stein(status='ready', modified=None))
        self.client.post.assert_not_called()
        self.stein.update_asset.assert_not_called()

    def test_fehlgeschlagenes_update_meldet_fehler(self):
        self.stein.update_asset.return_value = False
        with self.assertRaises(RuntimeError):
            self.sync(fahrzeug_divera(status=6, ts=TS_NEU), fahrzeug_stein(status='ready'))


class LaufTest(unittest.TestCase):
    def test_fehler_bei_einem_fahrzeug_betrifft_andere_nicht(self):
        d = [fahrzeug_divera(), dict(fahrzeug_divera(), id=8, name='Fahrzeug B', number='XX-5678')]
        s = [fahrzeug_stein(), dict(fahrzeug_stein(), id=80, name='XX-5678')]
        stein = mock.Mock()
        stein.get_assets.return_value = s
        aufrufe = []

        def sync_vehicle(client, key, st, dv, sv, direction, dry_run):
            aufrufe.append(dv['name'])
            if dv['name'] == 'Fahrzeug A':
                raise ValueError('Testfehler')

        with mock.patch.object(divera, 'getDataDivera', return_value=d), \
                mock.patch.object(divera, 'SteinAPI', return_value=stein), \
                mock.patch.object(divera, 'sync_vehicle', side_effect=sync_vehicle), \
                self.assertLogs(level='ERROR'):
            ok = divera.sync_once({'divera': {'accesskey': 'KEY'}, 'stein': {'buname': '1', 'apikey': 'K'}})
        self.assertFalse(ok)
        self.assertEqual(aufrufe, ['Fahrzeug A', 'Fahrzeug B'])
        stein.close.assert_called_once()

    def test_einzellauf_exitcode_und_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, 'config.json')
            hb = os.path.join(tmp, 'heartbeat')
            with open(cfg, 'w') as f:
                json.dump({'divera': {'accesskey': 'KEY'}, 'stein': {'buname': '1', 'apikey': 'K'}, 'sleep': 0}, f)
            with mock.patch.object(divera, 'sync_once', return_value=True):
                self.assertEqual(divera.main(['--config', cfg, '--heartbeat-file', hb]), 0)
            self.assertTrue(os.path.exists(hb))
            os.remove(hb)
            with mock.patch.object(divera, 'sync_once', return_value=False):
                self.assertEqual(divera.main(['--config', cfg, '--heartbeat-file', hb]), 1)
            self.assertFalse(os.path.exists(hb))
            self.assertEqual(divera.main(['--config', os.path.join(tmp, 'fehlt.json')]), 1)


class LogTest(unittest.TestCase):
    def test_accesskey_wird_maskiert(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(divera.MaskingFormatter('%(message)s'))
        log = logging.getLogger('masktest')
        log.addHandler(handler)
        log.propagate = False
        log.error('GET https://example.invalid/x?accesskey=GEHEIM123&a=1')
        try:
            raise RuntimeError("url 'https://example.invalid/y?accesskey=GEHEIM456'")
        except RuntimeError:
            log.exception('Fehler')
        ausgabe = stream.getvalue()
        self.assertNotIn('GEHEIM', ausgabe)
        self.assertIn('accesskey=***&a=1', ausgabe)

    def test_httpx_protokolliert_keine_anfragen(self):
        anfragen = []

        def antwort(request):
            anfragen.append(request)
            return divera.httpx.Response(200, json={'data': []})

        root = logging.getLogger()
        vorher = (root.handlers[:], root.level)
        stream = io.StringIO()
        try:
            with mock.patch('sys.stderr', stream):
                divera.setup_logging(debug=True)
                for name in ('httpx', 'httpcore', 'h2', 'hpack'):
                    self.assertEqual(logging.getLogger(name).level, logging.WARNING)
                client = divera.httpx.Client(transport=divera.httpx.MockTransport(antwort))
                self.assertEqual(divera.getDataDivera(client, 'GEHEIM789'), [])
                logging.info('Kontrollzeile')
        finally:
            root.handlers[:], root.level = vorher
        self.assertEqual(anfragen[0].url.params['accesskey'], 'GEHEIM789')
        self.assertIn('Kontrollzeile', stream.getvalue())
        self.assertNotIn('GEHEIM', stream.getvalue())
        self.assertNotIn('HTTP Request', stream.getvalue())


if __name__ == '__main__':
    unittest.main()
