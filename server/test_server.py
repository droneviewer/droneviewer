"""Tests de droneviewer-server, bibliothèque standard uniquement.

    python3 -m unittest test_server -v     (depuis server/)
"""
import io
import json
import os
import sqlite3
import tempfile
import unittest

import server


class FakeClock:
    def __init__(self, now=1_800_000_000):
        self.now = now

    def __call__(self):
        return self.now


class ServerTest(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".sqlite3")
        os.close(fd)
        os.unlink(self.db_path)
        self.clock = FakeClock()
        self.app = server.Server(self.db_path, clock=self.clock)

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def call(self, method, path, data=None, ip="192.0.2.1", token=None):
        body = json.dumps(data).encode() if data is not None else b""
        path, _, query = path.partition("?")
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(body)),
            "REMOTE_ADDR": ip,
            "HTTP_HOST": "sessions.exemple.fr",
            "wsgi.input": io.BytesIO(body),
        }
        if token:
            environ["HTTP_AUTHORIZATION"] = "Bearer " + token
        captured = {}

        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)

        chunks = self.app(environ, start_response)
        raw = b"".join(chunks)
        captured["body"] = raw
        try:
            captured["json"] = json.loads(raw.decode())
        except ValueError:
            captured["json"] = None
        return captured

    def call_form(self, path, form, token=None):
        """POST formulaire url-encodé, comme les pages /admin."""
        import urllib.parse
        body = urllib.parse.urlencode(form).encode()
        environ = {
            "REQUEST_METHOD": "POST", "PATH_INFO": path,
            "CONTENT_LENGTH": str(len(body)),
            "REMOTE_ADDR": "192.0.2.1",
            "HTTP_HOST": "sessions.exemple.fr",
            "wsgi.input": io.BytesIO(body)}
        if token:
            environ["HTTP_AUTHORIZATION"] = "Bearer " + token
        captured = {}

        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)

        captured["body"] = b"".join(self.app(environ, start_response))
        return captured

    def create(self, **overrides):
        data = {"pseudo": "PiloteTest", "lat": 48.8566, "lon": 2.3522,
                "precision": "exact", "duration_min": 120}
        data.update(overrides)
        return self.call("POST", "/api/sessions", data)

    # -- création et liste

    def test_create_and_list(self):
        result = self.create()
        self.assertTrue(result["status"].startswith("201"), result)
        self.assertIn("id", result["json"])
        self.assertIn("token", result["json"])
        listing = self.call("GET", "/api/sessions")
        sessions = listing["json"]["sessions"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["pseudo"], "PiloteTest")
        self.assertEqual(sessions[0]["state"], "ongoing")
        self.assertNotIn("token", sessions[0])

    def test_token_stored_hashed(self):
        token = self.create()["json"]["token"]
        conn = sqlite3.connect(self.db_path)
        stored = conn.execute(
            "SELECT token_hash FROM sessions").fetchone()[0]
        conn.close()
        self.assertNotEqual(stored, token)
        self.assertEqual(stored, server.hash_token(token))

    # -- validation

    def test_validation(self):
        bad_payloads = [
            {"pseudo": "", "lat": 48.0, "lon": 2.0},
            {"pseudo": "x" * 33, "lat": 48.0, "lon": 2.0},
            {"pseudo": "voir https://exemple.invalid", "lat": 48.0,
             "lon": 2.0},
            {"pseudo": "Ok", "lat": 91.0, "lon": 2.0},
            {"pseudo": "Ok", "lat": 48.0, "lon": -181.0},
            {"pseudo": "Ok", "lat": "48", "lon": 2.0},
            {"pseudo": "Ok", "lat": 48.0, "lon": 2.0,
             "precision": "flou"},
            {"pseudo": "Ok", "lat": 48.0, "lon": 2.0,
             "duration_min": 5},
            {"pseudo": "Ok", "lat": 48.0, "lon": 2.0,
             "duration_min": 9999},
        ]
        for payload in bad_payloads:
            result = self.call("POST", "/api/sessions", payload)
            self.assertTrue(result["status"].startswith("400"),
                            (payload, result["status"]))

    def test_approx_rounds_before_storage(self):
        self.create(lat=48.85661, lon=2.35221, precision="approx")
        session = self.call("GET", "/api/sessions")["json"]["sessions"][0]
        self.assertNotIn("lat", session)  # jamais affiche
        step = server.APPROX_STEP_DEG
        conn = sqlite3.connect(self.db_path)
        stored_lat = conn.execute(
            "SELECT lat FROM sessions").fetchone()[0]
        conn.close()
        self.assertAlmostEqual(stored_lat / step,
                               round(stored_lat / step), places=6)
        self.assertNotEqual(stored_lat, 48.85661)

    # -- heartbeat et suppression

    def test_heartbeat_extends(self):
        created = self.create(duration_min=15)["json"]
        self.clock.now += 10 * 60
        result = self.call(
            "POST", "/api/sessions/%s/heartbeat" % created["id"],
            {"duration_min": 60}, token=created["token"])
        self.assertTrue(result["status"].startswith("200"), result)
        self.assertEqual(result["json"]["ends_at"],
                         self.clock.now + 60 * 60)

    def test_heartbeat_wrong_token(self):
        created = self.create()["json"]
        result = self.call(
            "POST", "/api/sessions/%s/heartbeat" % created["id"],
            {}, token="mauvais-jeton")
        self.assertTrue(result["status"].startswith("403"), result)

    def test_delete_with_and_without_token(self):
        created = self.create()["json"]
        path = "/api/sessions/%s" % created["id"]
        refused = self.call("DELETE", path, {}, token="mauvais-jeton")
        self.assertTrue(refused["status"].startswith("403"), refused)
        accepted = self.call("DELETE", path, {}, token=created["token"])
        self.assertTrue(accepted["status"].startswith("200"), accepted)
        session = self.call("GET", "/api/sessions")["json"]["sessions"][0]
        self.assertEqual(session["state"], "cancelled")

    def test_unknown_session(self):
        result = self.call("DELETE", "/api/sessions/999", {},
                           token="peu-importe")
        self.assertTrue(result["status"].startswith("404"), result)

    # -- expiration, FIFO, débit

    def test_expiration(self):
        self.create(duration_min=15)
        self.clock.now += 16 * 60
        session = self.call("GET", "/api/sessions")["json"]["sessions"][0]
        self.assertEqual(session["state"], "past")

    def test_history_kept_and_paginated(self):
        self.app.rate_limit = 1000
        for i in range(55):
            result = self.create(pseudo="Pilote%02d" % i)
            self.assertTrue(result["status"].startswith("201"), result)
        listing = self.call("GET", "/api/sessions")["json"]
        self.assertEqual(listing["total"], 55)  # rien n'est purge
        self.assertEqual(len(listing["sessions"]), 55)
        page = self.call("GET", "/api/sessions")  # defaut 100
        self.assertEqual(page["json"]["limit"], 100)
        conn = sqlite3.connect(self.db_path)
        count = conn.execute(
            "SELECT COUNT(*) FROM sessions").fetchone()[0]
        conn.close()
        self.assertEqual(count, 55)

    # -- rendez-vous .ics, invites, notes

    def test_upcoming_session_and_ics(self):
        starts = self.clock.now + 86400
        created = self.create(starts_at=starts)["json"]
        session = self.call("GET", "/api/sessions")["json"]["sessions"][0]
        self.assertEqual(session["state"], "upcoming")
        ics = self.call("GET", "/api/sessions/%s.ics" % created["id"])
        self.assertTrue(ics["status"].startswith("404"), ics)
        text = server.calendar_ics([session], "http://test", 30)
        self.assertIn("BEGIN:VCALENDAR", text)
        self.assertIn("UID:%s@droneviewer" % created["id"], text)
        self.assertIn("DTSTART:", text)
        self.assertNotIn("GEO:", text)  # exact seulement par email
        self.assertIn("BEGIN:VALARM", text)
        self.assertIn("TRIGGER:-PT30M", text)
        calendar = self.call("GET", "/calendar.ics")
        self.assertTrue(calendar["status"].startswith("404"))

    def test_uuid7_unique_and_sortable(self):
        ids = [server.new_uuid7(1_700_000_000_000 + i * 1000)
               for i in range(20)]
        self.assertEqual(len(set(ids)), 20)
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(ids[0][14], "7")  # version

    def test_session_feedback(self):
        created = self.create()["json"]
        guest = self.call(
            "POST", "/api/sessions/%s/guests" % created["id"],
            {"pseudo": "Spectatrice"})["json"]
        # Spectatrice : super activite decouverte.
        done = self.call(
            "POST", "/api/sessions/%s/feedback" % created["id"],
            {"choice": "great"}, token=guest["token"])
        self.assertTrue(done["status"].startswith("200"), done)
        # Organisateur : tout le monde etait la.
        done = self.call(
            "POST", "/api/sessions/%s/feedback" % created["id"],
            {"choice": "everyone_came"}, token=created["token"])
        self.assertTrue(done["status"].startswith("200"), done)
        session = self.call("GET", "/api/sessions")["json"]["sessions"][0]
        self.assertEqual(
            session["feedback"]["spectator"]["great"], 1)
        self.assertEqual(
            session["feedback"]["organizer"]["everyone_came"], 1)
        # Choix hors liste refuse, mauvais jeton refuse.
        refused = self.call(
            "POST", "/api/sessions/%s/feedback" % created["id"],
            {"choice": "great"}, token=created["token"])
        self.assertTrue(refused["status"].startswith("400"), refused)
        refused = self.call(
            "POST", "/api/sessions/%s/feedback" % created["id"],
            {"choice": "great"}, token="mauvais")
        self.assertTrue(refused["status"].startswith("403"), refused)

    def test_invite_page_and_email(self):
        created = self.create()["json"]
        page = self.call("GET", "/invite/" + created["id"])
        self.assertTrue(page["status"].startswith("200"), page)
        self.assertIn("Recevoir l'invitation",
                      page["body"].decode())
        sent = []
        original = server.send_ics_email
        server.send_ics_email = lambda to, s, ics, subject, role="spectator", **kw: \
            sent.append((to, ics)) or True
        try:
            result = self.call(
                "POST", "/invite/" + created["id"],
                {"email": "spectateur@exemple.fr"})
        finally:
            server.send_ics_email = original
        self.assertTrue(result["json"]["email_sent"], result)
        self.assertEqual(sent[0][0], "spectateur@exemple.fr")
        self.assertIn("BEGIN:VEVENT", sent[0][1])
        self.assertIn("METHOD:REQUEST", sent[0][1])
        self.assertIn("ATTENDEE;", sent[0][1])
        self.assertIn("PARTSTAT=NEEDS-ACTION;RSVP=TRUE",
                      sent[0][1].replace("\r\n ", ""))
        self.assertIn("mailto:spectateur@exemple.fr", sent[0][1])
        self.assertIn("GEO:48.856600;2.352200", sent[0][1])
        self.assertIn("/invite/" + created["id"], sent[0][1])
        refused = self.call("POST", "/invite/" + created["id"],
                            {"email": "pas-un-email"})
        self.assertTrue(refused["status"].startswith("400"), refused)

    def test_organizer_notified_of_spectator_email(self):
        created = self.create(
            organizer_email="pilote@exemple.fr")["json"]
        sent = []
        original_ics = server.send_ics_email
        original_plain = server.send_plain_email
        server.send_ics_email = lambda to, s, ics, subject, role="spectator", **kw: True
        server.send_plain_email = lambda to, subject, body: \
            sent.append((to, body)) or True
        try:
            result = self.call(
                "POST", "/invite/" + created["id"],
                {"email": "spectateur@exemple.fr"})
        finally:
            server.send_ics_email = original_ics
            server.send_plain_email = original_plain
        self.assertTrue(result["json"]["organizer_notified"], result)
        self.assertEqual(sent[0][0], "pilote@exemple.fr")
        self.assertIn("spectateur@exemple.fr", sent[0][1])

    def test_organizer_email_receives_ics(self):
        sent = []
        original = server.send_ics_email
        server.send_ics_email = lambda to, s, ics, subject, role="spectator", **kw: \
            sent.append((to, ics)) or True
        try:
            created = self.create(
                organizer_email="pilote@exemple.fr")["json"]
        finally:
            server.send_ics_email = original
        self.assertTrue(created["email_sent"], created)
        self.assertEqual([item[0] for item in sent],
                         ["pilote@exemple.fr"])
        self.assertIn("METHOD:REQUEST", sent[0][1])
        self.assertIn("mailto:pilote@exemple.fr", sent[0][1])
        self.assertIn("RSVP=TRUE", sent[0][1].replace("\r\n ", ""))
        session = self.call(
            "GET", "/api/sessions")["json"]["sessions"][0]
        self.assertNotIn("organizer_email", session)

    def test_itip_invitation_message_and_cancellation(self):
        created = self.create(
            organizer_email="pilote@exemple.fr")["json"]
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM sessions WHERE id = ?",
            (created["id"],)).fetchone()
        session = server.session_private(
            conn, row, self.clock.now)
        conn.close()
        old_cache = dict(server._settings_cache)
        old_send = server._send_message
        messages = []
        server._settings_cache = {
            "project_email": "projet@exemple.fr",
            "smtp_from": "projet@exemple.fr"}
        server._send_message = lambda message: \
            messages.append(message) or True
        try:
            for method, role, email in (
                    ("REQUEST", "organizer",
                     "pilote@exemple.fr"),
                    ("REQUEST", "spectator",
                     "spectateur@exemple.fr"),
                    ("CANCEL", "spectator",
                     "spectateur@exemple.fr")):
                ics = server.invitation_ics(
                    session, "https://sessions.exemple.fr", 30,
                    email, role=role, method=method)
                self.assertIn("METHOD:" + method, ics)
                self.assertIn(
                    "ORGANIZER;CN=\"PiloteTest\":"
                    "mailto:projet@exemple.fr", ics)
                self.assertIn("mailto:" + email, ics)
                self.assertTrue(server.send_ics_email(
                    email, session, ics, "Invitation",
                    role=role, method=method))
        finally:
            server._settings_cache = old_cache
            server._send_message = old_send
        self.assertEqual(len(messages), 3)
        for message, method in zip(
                messages, ("REQUEST", "REQUEST", "CANCEL")):
            calendar_parts = [
                part for part in message.walk()
                if part.get_content_type() == "text/calendar"]
            # Forme Gmail : une seule partie iMIP en alternative,
            # CRLF préservés, plus invite.ics en application/ics.
            self.assertEqual(len(calendar_parts), 1)
            self.assertEqual(
                calendar_parts[0].get_param("method"), method)
            payload = calendar_parts[0].get_payload(decode=True)
            self.assertIn(b"METHOD:" + method.encode() + b"\r\n",
                          payload)
            self.assertNotIn(b"\n", payload.replace(b"\r\n", b""))
            attachments = [
                part for part in message.walk()
                if part.get_content_type() == "application/ics"]
            self.assertEqual(len(attachments), 1)
            self.assertEqual(attachments[0].get_filename(),
                             "invite.ics")
            alternatives = [
                part.get_content_type()
                for part in message.get_payload()[0].get_payload()]
            self.assertEqual(
                alternatives,
                ["text/plain", "text/html", "text/calendar"])
            self.assertIn("projet@exemple.fr", message["From"])
            self.assertTrue(message["Date"])
            self.assertTrue(message["Message-ID"])
            self.assertEqual(message["Reply-To"],
                             "projet@exemple.fr")
        self.assertIn("acceptez-la", messages[0].get_body(
            ("plain",)).get_content())
        self.assertIn("annule le rendez-vous",
                      messages[2].get_body(
                          ("plain",)).get_content())

    def test_ksuite_calendar_sync_create_invite_cancel(self):
        conn = server.connect(self.db_path)
        for key, value in {
                "project_email": "projet@exemple.fr",
                "infomaniak_calendar_token": "jeton-test",
                "infomaniak_calendar_id": "123",
                "infomaniak_calendar_timezone": "Europe/Paris",
        }.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?)",
                (key, value))
        conn.commit()
        conn.close()
        calls = []
        state = {"attendees": []}

        def fake_api(method, path, payload=None):
            calls.append((method, path, payload))
            if method == "POST":
                state["attendees"] = payload["attendees"]
                return {"id": 456, "attendees": state["attendees"]}
            if method == "GET":
                return {"attendees": state["attendees"]}
            if method == "PUT":
                state["attendees"] = payload["attendees"]
                return {"id": 456, "attendees": state["attendees"]}
            if method == "DELETE":
                return {}
            raise AssertionError(method)

        original_api = server._calendar_api
        original_ics = server.send_ics_email
        original_plain = server.send_plain_email
        server._calendar_api = fake_api
        server.send_ics_email = lambda *args, **kwargs: False
        server.send_plain_email = lambda *args, **kwargs: True
        try:
            created = self.create(
                organizer_email="pilote@exemple.fr",
                starts_at=self.clock.now + 3600)["json"]
            self.assertTrue(created["email_sent"], created)
            invited = self.call(
                "POST", "/invite/" + created["id"],
                {"email": "spectateur@exemple.fr"})
            self.assertTrue(invited["json"]["email_sent"], invited)
            cancelled = self.call(
                "DELETE", "/api/sessions/%s" % created["id"],
                {}, token=created["token"])
            self.assertTrue(
                cancelled["status"].startswith("200"), cancelled)
        finally:
            server._calendar_api = original_api
            server.send_ics_email = original_ics
            server.send_plain_email = original_plain
        self.assertEqual(
            [call[0] for call in calls],
            ["POST", "GET", "PUT", "DELETE"])
        create_body = calls[0][2]
        self.assertEqual(create_body["calendar_id"], 123)
        self.assertTrue(create_body["notifyAttendees"])
        self.assertEqual(
            [(a["address"], a["state"])
             for a in create_body["attendees"]],
            [("projet@exemple.fr", "ACCEPTED"),
             ("pilote@exemple.fr", "NEEDS-ACTION")])
        invite_body = calls[2][2]
        self.assertIn(
            ("spectateur@exemple.fr", "NEEDS-ACTION"),
            [(a["address"], a["state"])
             for a in invite_body["attendees"]])
        self.assertTrue(invite_body["notifyAttendees"])
        self.assertTrue(invite_body["imip_request"])
        self.assertEqual(calls[3][2], {
            "notifyAttendees": True, "imip_request": True})

    def test_push_subscription(self):
        result = self.call("POST", "/api/push/subscribe", {
            "endpoint": "https://push.exemple.fr/abc",
            "keys": {"p256dh": "cle", "auth": "secret"}})
        self.assertTrue(result["json"]["subscribed"], result)
        conn = sqlite3.connect(self.db_path)
        count = conn.execute(
            "SELECT COUNT(*) FROM push_subscriptions").fetchone()[0]
        conn.close()
        self.assertEqual(count, 1)
        sw = self.call("GET", "/sw.js")
        self.assertIn("showNotification", sw["body"].decode())
        refused = self.call("POST", "/api/push/subscribe",
                            {"endpoint": "http://insecure"})
        self.assertTrue(refused["status"].startswith("400"), refused)

    def test_presentation_message_and_courtesy(self):
        created = self.create(
            place_name="Plaine de jeux")["json"]
        session = self.call("GET", "/api/sessions")["json"]["sessions"][0]
        ics = server.calendar_ics([session], "http://test", 30)
        self.assertIn("session drone", ics)
        self.assertIn("Plaine de jeux", ics)
        self.assertNotIn("google.com/maps", ics)
        self.assertNotIn("48.8566", ics)
        self.assertIn("courtoise", ics)
        self.assertIn("bière", ics)

    def test_admin_settings(self):
        import urllib.parse
        os.environ["DRONEVIEWER_ADMIN_TOKEN"] = "jeton-test"
        try:
            # Sans cookie : formulaire de connexion.
            page = self.call("GET", "/admin")
            self.assertIn("Jeton admin", page["body"].decode())
            # Connexion puis cookie.
            body = urllib.parse.urlencode(
                {"token": "jeton-test"}).encode()
            environ = {
                "REQUEST_METHOD": "POST", "PATH_INFO": "/admin/login",
                "CONTENT_LENGTH": str(len(body)),
                "REMOTE_ADDR": "192.0.2.1",
                "wsgi.input": io.BytesIO(body)}
            captured = {}
            self.app(environ, lambda s, h: captured.update(
                status=s, headers=dict(h)))
            cookie = captured["headers"]["Set-Cookie"].split(";")[0]
            # Enregistrement des reglages SMTP.
            body = urllib.parse.urlencode({
                "smtp_host": "smtp.exemple.fr", "smtp_port": "587",
                "smtp_user": "pilote", "smtp_password": "motdepasse-prive",
                "smtp_from": "vol@exemple.fr", "smtp_tls": "on",
            }).encode()
            environ = {
                "REQUEST_METHOD": "POST",
                "PATH_INFO": "/admin/settings",
                "CONTENT_LENGTH": str(len(body)),
                "REMOTE_ADDR": "192.0.2.1", "HTTP_COOKIE": cookie,
                "wsgi.input": io.BytesIO(body)}
            chunks = self.app(environ, lambda s, h: None)
            text = b"".join(chunks).decode()
            self.assertIn("smtp.exemple.fr", text)
            self.assertNotIn("motdepasse-prive", text)  # jamais reaffiche
            self.assertEqual(server.setting("smtp_host"),
                             "smtp.exemple.fr")
            self.assertEqual(server.setting("smtp_password"),
                             "motdepasse-prive")
        finally:
            del os.environ["DRONEVIEWER_ADMIN_TOKEN"]

    def test_no_feedback_before_start(self):
        created = self.create(
            starts_at=self.clock.now + 3600)["json"]
        guest = self.call(
            "POST", "/api/sessions/%s/guests" % created["id"],
            {"pseudo": "TropTot"})["json"]
        refused = self.call(
            "POST", "/api/sessions/%s/feedback" % created["id"],
            {"choice": "great"}, token=guest["token"])
        self.assertTrue(refused["status"].startswith("400"), refused)

    def test_rate_limit(self):
        self.app.rate_limit = 2
        self.assertTrue(self.create()["status"].startswith("201"))
        self.assertTrue(self.create()["status"].startswith("201"))
        refused = self.create()
        self.assertTrue(refused["status"].startswith("429"), refused)
        other_ip = self.call("POST", "/api/sessions",
                             {"pseudo": "Autre", "lat": 48.0, "lon": 2.0},
                             ip="192.0.2.2")
        self.assertTrue(other_ip["status"].startswith("201"), other_ip)

    # -- page publique

    def test_public_page(self):
        self.create(pseudo='Pilote & "Cie"')
        page = self.call("GET", "/")
        self.assertTrue(page["status"].startswith("200"), page)
        text = page["body"].decode()
        self.assertIn("En cours", text)
        self.assertNotIn("48.8566", text)  # coordonnees privees
        self.assertIn("Lieu dégagé et autorisé", text)  # avertissement court
        self.assertIn("Pilote &amp; &quot;Cie&quot;", text)  # échappé

    def test_public_page_past_is_grey(self):
        self.create(duration_min=15)
        self.clock.now += 3600
        text = self.call("GET", "/")["body"].decode()
        self.assertIn("session past", text)
        self.assertIn("Passée", text)



    # -- confidentialité, modération, sauvegarde

    def test_confidentialite_page_and_links(self):
        created = self.create()["json"]
        page = self.call("GET", "/confidentialite")
        self.assertTrue(page["status"].startswith("200"), page)
        text = page["body"].decode()
        for expected in ("Confidentialité", "Droit à l'image",
                         "30 jours", "pas de liste de diffusion",
                         "ne sont jamais", "effacement",
                         "à compléter"):
            self.assertIn(expected, text)
        self.assertNotIn("48.8566", text)
        # Liens depuis la page publique et la page d'invitation.
        home = self.call("GET", "/")["body"].decode()
        self.assertIn('href="/confidentialite"', home)
        # Page publique présentable à un relecteur externe :
        # présentation du projet et lien vers le dépôt de code.
        self.assertIn("sessions de vol partagées", home)
        self.assertIn("sans application à installer", home)
        self.assertIn(
            'href="https://github.com/droneviewer/droneviewer"',
            home)
        invite = self.call(
            "GET", "/invite/" + created["id"])["body"].decode()
        self.assertIn('href="/confidentialite"', invite)
        self.assertIn("filmée ou enregistrée", invite)
        # Phrase droit à l'image aussi dans le .ics d'invitation.
        session = self.call("GET", "/api/sessions")["json"]["sessions"][0]
        ics = server.calendar_ics([session], "http://test", 30)
        self.assertIn("Droit à l'image", ics)

    def test_admin_moderation(self):
        os.environ["DRONEVIEWER_ADMIN_TOKEN"] = "jeton-test"
        try:
            created = self.create(
                place_name="Plaine de jeux",
                organizer_email="pilote@exemple.fr")["json"]
            form = {"session_id": created["id"], "confirm": "on"}
            # Sans auth : refusé, session intacte.
            refused = self.call_form("/admin/moderation/cancel", form)
            self.assertTrue(refused["status"].startswith("403"),
                            refused)
            # Sans confirmation : non annulée.
            unconfirmed = self.call_form(
                "/admin/moderation/cancel",
                {"session_id": created["id"]}, token="jeton-test")
            self.assertIn("non annulée",
                          unconfirmed["body"].decode())
            session = self.call(
                "GET", "/api/sessions")["json"]["sessions"][0]
            self.assertEqual(session["state"], "ongoing")
            sequence_before = session["sequence"]
            # La liste de modération ne montre ni email ni coords.
            admin = self.call("GET", "/admin", token="jeton-test")
            admin_text = admin["body"].decode()
            self.assertIn("Modération des sessions", admin_text)
            self.assertIn("Plaine de jeux", admin_text)
            self.assertNotIn("pilote@exemple.fr", admin_text)
            self.assertNotIn("48.8566", admin_text)
            # Avec auth et confirmation : annulée, sequence + 1.
            done = self.call_form("/admin/moderation/cancel", form,
                                  token="jeton-test")
            self.assertTrue(done["status"].startswith("200"), done)
            self.assertIn("annulée par modération",
                          done["body"].decode())
            session = self.call(
                "GET", "/api/sessions")["json"]["sessions"][0]
            self.assertEqual(session["state"], "cancelled")
            self.assertEqual(session["sequence"],
                             sequence_before + 1)
            # Journalisée, sans donnée personnelle.
            conn = sqlite3.connect(self.db_path)
            actions = conn.execute(
                "SELECT action, session_id FROM admin_actions"
            ).fetchall()
            conn.close()
            self.assertEqual(actions,
                             [("cancel_session", created["id"])])
            # Deuxième retrait : sans effet, pas de double journal.
            again = self.call_form("/admin/moderation/cancel", form,
                                   token="jeton-test")
            self.assertIn("déjà annulée", again["body"].decode())
        finally:
            del os.environ["DRONEVIEWER_ADMIN_TOKEN"]

    def test_admin_backup(self):
        os.environ["DRONEVIEWER_ADMIN_TOKEN"] = "jeton-test"
        try:
            created = self.create()["json"]
            refused = self.call("GET", "/admin/sauvegarde.sqlite3")
            self.assertTrue(refused["status"].startswith("403"),
                            refused)
            done = self.call("GET", "/admin/sauvegarde.sqlite3",
                             token="jeton-test")
            self.assertTrue(done["status"].startswith("200"), done)
            disposition = done["headers"]["Content-Disposition"]
            self.assertIn("droneviewer-server-", disposition)
            self.assertTrue(disposition.rstrip('"')
                            .endswith(".sqlite3"), disposition)
            # Fichier SQLite valide et cohérent : la session y est.
            fd, path = tempfile.mkstemp(suffix=".sqlite3")
            try:
                with os.fdopen(fd, "wb") as backup_file:
                    backup_file.write(done["body"])
                conn = sqlite3.connect(path)
                integrity = conn.execute(
                    "PRAGMA integrity_check").fetchone()[0]
                ids = [row[0] for row in conn.execute(
                    "SELECT id FROM sessions")]
                conn.close()
            finally:
                os.unlink(path)
            self.assertEqual(integrity, "ok")
            self.assertEqual(ids, [created["id"]])
        finally:
            del os.environ["DRONEVIEWER_ADMIN_TOKEN"]

if __name__ == "__main__":
    unittest.main()
