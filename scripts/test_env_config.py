#!/usr/bin/env python3
"""Configuration personnelle .env : exemple vide, priorites, secrets."""
import os
import re
import subprocess
import sys
import tempfile

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
example = open(os.path.join(root, ".env.example")).read()
server_example = open(os.path.join(root, "server", ".env.example")).read()
assert example == server_example
keys = []
for line in example.splitlines():
    if re.match(r"^[A-Z][A-Z0-9_]*=", line):
        key, value = line.split("=", 1)
        assert value == "", (key, "valeur dans .env.example")
        keys.append(key)
# Tous les services : serveur, SMTP, API mail, agenda, captcha,
# push, certificat, carte/portail/admin/flux/meteo/modeles DV_*.
for key in (
        "DRONEVIEWER_ADMIN_TOKEN", "DRONEVIEWER_SMTP_PASSWORD",
        "DRONEVIEWER_MAIL_API_TOKEN",
        "DRONEVIEWER_INFOMANIAK_CALENDAR_TOKEN",
        "DRONEVIEWER_HCAPTCHA_SECRET",
        "DRONEVIEWER_VAPID_PRIVATE_KEY", "DRONEVIEWER_DOMAIN",
        "DRONEVIEWER_PROJECT_EMAIL", "DV_SOCIAL_SERVER_DEFAULT",
        "DV_SOCIAL_MAP_DEFAULT_LAT", "DV_AP_SSID", "DV_STREAM_NAME",
        "DV_CERT_KNOWN_HOSTS", "DV_GITHUB_REPO",
        "DV_XFEAT_MODEL_BASE_URL", "DV_MIDAS_MODEL_BASE_URL"):
    assert key in keys, key
conf_keys = re.findall(r"^(DV_[A-Z0-9_]+)=", open(
    os.path.join(root, "config", "droneviewer.conf")).read(), re.M)
assert set(conf_keys) <= set(keys), set(conf_keys) - set(keys)
assert ".env" in open(os.path.join(root, ".gitignore")).read()

with tempfile.TemporaryDirectory() as tmp:
    env_file = os.path.join(tmp, ".env")
    with open(env_file, "w") as f:
        f.write("# personnel\n")
        f.write("DV_SOCIAL_SERVER_DEFAULT=https://social.example.invalid\n")
        f.write("DV_SOCIAL_MAP_DEFAULT_LAT=\n")
        f.write("export DRONEVIEWER_HCAPTCHA_SECRET=secret-test\n")
        f.write("DRONEVIEWER_SMTP_HOST='smtp.example.invalid'\n")
    code = (
        "import os,sys;sys.path.insert(0,'roles/app/files');"
        "import dvconfig;"
        "assert dvconfig.CONF['DV_SOCIAL_SERVER_DEFAULT'].endswith('example.invalid');"
        "assert not dvconfig.CONF.get('DV_SOCIAL_MAP_DEFAULT_LAT');"
        "assert os.environ['DRONEVIEWER_HCAPTCHA_SECRET']=='secret-test';"
        "assert os.environ['DRONEVIEWER_SMTP_HOST']=='smtp.example.invalid';"
        "print('env ok')")
    env = dict(os.environ, DRONEVIEWER_ENV_FILE=env_file)
    env.pop("DRONEVIEWER_HCAPTCHA_SECRET", None)
    env.pop("DRONEVIEWER_SMTP_HOST", None)
    out = subprocess.run([sys.executable, "-c", code], cwd=root,
                         env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr

# Serveur : environnement/.env prime sur la base, secret hors SQLite.
sys.path.insert(0, os.path.join(root, "server"))
os.environ["DRONEVIEWER_SMTP_HOST"] = "env.example.invalid"
import server  # noqa: E402
server._settings_cache = {"smtp_host": "db.example.invalid"}
assert server.setting("smtp_host") == "env.example.invalid"
del os.environ["DRONEVIEWER_SMTP_HOST"]
assert server.setting("smtp_host") == "db.example.invalid"
print("configuration .env tous services : OK")
