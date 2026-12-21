#!/usr/bin/env python3
"""Mot de passe unique admin et SSH : synchronisation deux sens.
Donnees simulees, aucun compte reel touche, aucun secret reel."""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                "roles", "app", "files"))
import admin  # noqa: E402


def crypt_hash(password, salt="testsalt"):
    return subprocess.check_output(
        ["openssl", "passwd", "-6", "-salt", salt, "-stdin"],
        input=password.encode()).decode().strip()


# Verification crypt(3) : bon et mauvais mot de passe, hash
# verrouille ou absent refuses.
stored = crypt_hash("MotDePasseTest1")
assert admin._check_crypt("MotDePasseTest1", stored)
assert not admin._check_crypt("autre", stored)
assert not admin._check_crypt("MotDePasseTest1", "!")
assert not admin._valid_password_hash("!")
assert not admin._valid_password_hash("*")
assert admin._valid_password_hash(stored)

with tempfile.TemporaryDirectory() as tmp:
    admin.HASH_FILE = os.path.join(tmp, "admin.hash")
    system = {"hash": ""}

    # Sens systeme -> admin : `passwd` pose un nouveau hash
    # systeme, l'admin le recopie en miroir et l'ancien mot de
    # passe admin ne rouvre rien.
    admin._system_password_hash = lambda user="droneviewer": system["hash"]
    admin._write_admin_hash(crypt_hash("AncienAdmin123"))
    system["hash"] = crypt_hash("NouveauSysteme123", "autresalt")
    assert admin.check_password("droneviewer", "NouveauSysteme123")
    assert not admin.check_password("droneviewer", "AncienAdmin123")
    assert open(admin.HASH_FILE).read().strip() == system["hash"]
    assert oct(os.stat(admin.HASH_FILE).st_mode)[-3:] == "600"

    # Sens admin/Bluetooth -> systeme : set_password pose le hash
    # sur le compte systeme par usermod, puis le miroir admin.
    calls = []
    real_run = admin.subprocess.run

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "usermod":
            system["hash"] = cmd[2]
            return subprocess.CompletedProcess(cmd, 0)
        return real_run(cmd, **kwargs)

    admin.subprocess.run = fake_run
    try:
        ok, _message = admin.set_password("DepuisAdmin123")
    finally:
        admin.subprocess.run = real_run
    assert ok
    usermod_calls = [c for c in calls if c[0] == "usermod"]
    assert usermod_calls and usermod_calls[0][:2] == ["usermod", "-p"]
    assert usermod_calls[0][3] == "droneviewer"
    assert system["hash"] == open(admin.HASH_FILE).read().strip()
    assert admin.check_password("droneviewer", "DepuisAdmin123")

    # Echec systeme : rien ne change, ni systeme ni admin.
    before_system, before_admin = system["hash"], \
        open(admin.HASH_FILE).read()

    def failing_run(cmd, **kwargs):
        if cmd[0] == "usermod":
            return subprocess.CompletedProcess(cmd, 1)
        return real_run(cmd, **kwargs)

    admin.subprocess.run = failing_run
    try:
        ok, _message = admin.set_password("NeDoitPasPasser1")
    finally:
        admin.subprocess.run = real_run
    assert not ok
    assert system["hash"] == before_system
    assert open(admin.HASH_FILE).read() == before_admin

print("Mot de passe unique admin et SSH : synchronisation OK.")
