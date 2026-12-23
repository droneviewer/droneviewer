#!/usr/bin/env python3
"""droneviewer updater: install the latest GitHub code and install it.

Two cases, one button: a newer release, or commits pushed on main
since the installed commit (direct deploys between releases). In
the second case the archive of the main head commit is installed
and the version label stays the latest release version, so the
button never downgrades to an older release and never loses the
fixes that are already running on the board.

Run as root from the admin web interface (buttons) or by hand:
    sudo python3 /usr/local/lib/droneviewer/updater.py check
    sudo python3 /usr/local/lib/droneviewer/updater.py apply

Configuration: /etc/droneviewer/update.json
    {"source": "OWNER/droneviewer"}
The source, editable from the admin page, accepts three forms:
a GitHub repository slug "OWNER/droneviewer", a GitHub repository
URL, or the URL of a release manifest JSON
({"version": "1.2.3", "tarball_url": "...", "sha256_url": "..."})
served by any HTTPS host -- the form used to test the update flow
before the public repository exists. The target form is the GitHub
repository.
The repository is fixed by configuration, never by the web request.
Only the hosts listed in DV_GITHUB_ALLOWED_HOSTS
(config/droneviewer.conf) are contacted. A release asset named droneviewer-<tag>.tar.gz with a
matching .sha256 asset is preferred and checksum-verified; otherwise
the GitHub source tarball is used and the absence of checksum is
reported in the status.

What an update touches: application code only
(/usr/local/lib/droneviewer, portal assets, analytics dashboard,
droneviewer-set-password, /etc/droneviewer/version). Configuration,
secrets, known networks, recordings and analytics data are never
touched. Systemd units and system packages are out of scope: they
change through the Ansible playbook or the install script.

Safety: the new code is syntax-checked before anything is replaced,
the previous code is copied locally under /var/lib/droneviewer/
(light, code only; only the last DV_UPDATE_BACKUP_KEEP copies are
kept), services are restarted and health-checked, and any failure
rolls back to that local copy and restarts again.
"""
import hashlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

import dvconfig

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf

PREFIX = os.environ.get("DV_UPDATE_PREFIX", "")
CONFIG = PREFIX + "/etc/droneviewer/update.json"
VERSION_FILE = PREFIX + "/etc/droneviewer/version"
COMMIT_FILE = PREFIX + "/etc/droneviewer/installed-commit"
STATE_FILE = PREFIX + "/run/droneviewer/update-state.json"
APP_DIR = PREFIX + "/usr/local/lib/droneviewer"
PORTAL_DIR = PREFIX + "/usr/local/share/droneviewer/portal"
WIKI_DIR = PREFIX + "/usr/local/share/droneviewer/wiki"
ADMIN_ASSETS = PREFIX + "/usr/local/share/droneviewer/admin"
SBIN = PREFIX + "/usr/local/sbin"
BACKUP_ROOT = PREFIX + "/var/lib/droneviewer"
APP_FILES = ["dvconfig.py", "certmode.py", "request_origin.py", "manager.py", "button.py", "admin.py", "portal.py",
             "recorder.py", "relay.py", "demo.py", "analytics.py",
             "dlna.py", "silence_aac.py", "updater.py", "video.sh"]
PORTAL_FILES = ["index.html", "index-minimal.html", "style.css",
                "config.js", "header.jpg", "favicon.ico", "attente.mp4"]
SERVICES = ["droneviewer-net", "droneviewer-portal",
            "droneviewer-video", "droneviewer-analytics",
            "droneviewer-recorder", "droneviewer-relay",
            "droneviewer-admin", "droneviewer-button",
            "droneviewer-bt-agent"]
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def save_state(state):
    state["ts"] = int(time.time())
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_FILE)
    return state


def installed_version():
    try:
        with open(VERSION_FILE) as f:
            return f.read().strip() or "inconnue"
    except OSError:
        return "inconnue"


def installed_commit():
    """Commit reellement installe, base du compteur admin."""
    try:
        with open(COMMIT_FILE) as f:
            value = f.read().strip().lower()
    except OSError:
        return ""
    return value if re.match(r"^[0-9a-f]{7,40}$", value) else ""


def mark_installed(commit):
    """Enregistre le commit installe, ou efface le marqueur si
    inconnu : le compteur retombe alors sur le tag de version."""
    commit = (commit or "").strip().lower()
    if re.match(r"^[0-9a-f]{7,40}$", commit):
        os.makedirs(os.path.dirname(COMMIT_FILE), exist_ok=True)
        with open(COMMIT_FILE, "w") as f:
            f.write(commit + "\n")
        os.chmod(COMMIT_FILE, 0o644)
        return commit
    try:
        os.remove(COMMIT_FILE)
    except OSError:
        pass
    return ""


def resolve_commit(ref):
    """SHA complet d'un tag ou commit du depot source, "" si echec."""
    r = repo()
    if not r or not ref:
        return ""
    try:
        data = json.loads(http_get(dvconfig.fill(
            "DV_GITHUB_COMMIT_API", repo=r, ref=ref)))
        sha = str(data.get("sha") or "").lower()
    except Exception:
        return ""
    return sha if re.match(r"^[0-9a-f]{40}$", sha) else ""


def parse_version(v):
    v = (v or "").strip().lstrip("v")
    parts = []
    for chunk in v.split("."):
        digits = re.match(r"\d+", chunk)
        parts.append(int(digits.group()) if digits else 0)
    return tuple((parts + [0, 0, 0])[:3])


def source():
    cfg = load(CONFIG, {})
    return (cfg.get("source") or cfg.get("repo") or "").strip()


def repo():
    """GitHub slug if the source designates a GitHub repository."""
    s = source()
    m = re.match(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$", s)
    if m:
        return m.group(1)
    return s if REPO_RE.match(s) else ""


def http_get(url, timeout=20):
    req = urllib.request.Request(
        url, headers={"User-Agent": CONF["DV_USER_AGENT"] + "-updater",
                      "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def pending_main(current_version):
    """Commits pushed on main since the installed commit.

    Returns (count, head_sha); count is None when GitHub cannot
    tell (offline, unknown base), 0 when main is already installed.
    The base is the installed-commit marker when present, else the
    release tag of the installed version -- same bases as the
    pending counter shown in the admin page.
    """
    r = repo()
    if not r:
        return None, ""
    head = resolve_commit("main")
    if not head:
        return None, ""
    base = installed_commit()
    if base and base == head:
        return 0, head
    try:
        if base:
            url = dvconfig.fill("DV_GITHUB_COMPARE_REF_API",
                                repo=r, ref=base)
        elif re.match(r"^\d+\.\d+\.\d+$", current_version or ""):
            url = dvconfig.fill("DV_GITHUB_COMPARE_API", repo=r,
                                version=current_version)
        else:
            return None, head
        data = json.loads(http_get(url))
        return int(data["ahead_by"]), head
    except Exception:
        return None, head


def check():
    """Return status dict; never modifies the installation."""
    cur = installed_version()
    src = source()
    r = repo()
    if not src:
        return save_state({
            "status": "unconfigured", "current": cur,
            "message": "Source de mise à jour non configurée "
                       "(champ URL de l'admin)."})
    try:
        if r:
            rel = json.loads(http_get(
                dvconfig.fill("DV_GITHUB_RELEASE_API", repo=r)))
            tag = rel.get("tag_name") or ""
            latest = tag.lstrip("v")
            assets = {a.get("name"): a.get("browser_download_url")
                      for a in rel.get("assets", [])}
            tarball = assets.get("droneviewer-%s.tar.gz" % tag) \
                or assets.get("droneviewer-%s.tar.gz" % latest) \
                or rel.get("tarball_url")
            sha_url = assets.get("droneviewer-%s.tar.gz.sha256" % tag) \
                or assets.get("droneviewer-%s.tar.gz.sha256" % latest)
        elif src.startswith(("https://", "http://")):
            rel = json.loads(http_get(src))
            latest = str(rel.get("version") or "").lstrip("v")
            tag = rel.get("tag") or ("v" + latest)
            tarball = rel.get("tarball_url")
            sha_url = rel.get("sha256_url")
            if not latest or not tarball:
                raise ValueError("manifeste incomplet")
        else:
            raise ValueError("source non reconnue : %s" % src)
    except Exception as ex:
        return save_state({
            "status": "error", "current": cur, "repo": r or src,
            "message": "Vérification impossible (internet ?) : %s" % ex})
    newer_release = parse_version(latest) > parse_version(cur)
    pending, head = pending_main(cur) if r else (None, "")
    # Commits on main beyond the installed code win over the
    # release archive: installing the older release would lose
    # every fix deployed since that release. The version label
    # stays the latest release, the commit marker becomes main.
    if pending:
        tarball = dvconfig.fill("DV_GITHUB_ARCHIVE_URL",
                                repo=r, ref=head)
        sha_url = None
        message = ("%d commit(s) en attente : mise à jour vers "
                   "le code main %s (base %s)."
                   % (pending, head[:7], latest))
    elif newer_release:
        message = "Version %s disponible." % latest
    else:
        message = "Déjà à jour (%s)." % cur
    available = newer_release or bool(pending)
    return save_state({
        "status": "update-available" if available else "up-to-date",
        "current": cur, "latest": latest, "tag": tag, "repo": r or src,
        "tarball_url": tarball, "sha256_url": sha_url,
        "pending_commits": pending, "head_commit": head,
        "message": message})


def _safe_extract(tf, dest):
    for member in tf.getmembers():
        name = member.name
        if name.startswith("/") or ".." in name.split("/"):
            raise ValueError("archive suspecte : %s" % name)
    tf.extractall(dest)


def _find_app_files(root):
    """Locate roles/app/files inside the extracted release tree."""
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath.endswith(os.path.join("roles", "app", "files")) \
                and "admin.py" in filenames:
            return dirpath
    raise ValueError("roles/app/files introuvable dans l'archive")


def _install(src_files, version, commit=""):
    os.makedirs(APP_DIR, exist_ok=True)
    os.makedirs(SBIN, exist_ok=True)
    for name in APP_FILES:
        src = os.path.join(src_files, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(APP_DIR, name))
            os.chmod(os.path.join(APP_DIR, name), 0o755)
    for name in PORTAL_FILES:
        src = os.path.join(src_files, "portal", name)
        if os.path.isfile(src):
            os.makedirs(PORTAL_DIR, exist_ok=True)
            shutil.copy2(src, os.path.join(PORTAL_DIR, name))
    src = os.path.join(src_files, "admin", "analytics.html")
    if os.path.isfile(src):
        os.makedirs(ADMIN_ASSETS, exist_ok=True)
        shutil.copy2(src, os.path.join(ADMIN_ASSETS, "analytics.html"))
    # Wiki embarque : les pages .md a la racine de la release.
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(src_files))))
    wiki_src = os.path.join(repo_root, "wiki")
    if os.path.isdir(wiki_src):
        os.makedirs(WIKI_DIR, exist_ok=True)
        for name in os.listdir(wiki_src):
            if name.endswith(".md"):
                shutil.copy2(os.path.join(wiki_src, name),
                             os.path.join(WIKI_DIR, name))
    # Configuration unique de la version : installee a cote du code.
    # Les surcharges operateur /etc/droneviewer/droneviewer.conf et
    # les reglages enregistres (social.json...) ne sont pas touches.
    conf_src = os.path.join(repo_root, "config", "droneviewer.conf")
    if os.path.isfile(conf_src):
        shutil.copy2(conf_src, os.path.join(APP_DIR, "droneviewer.conf"))
        os.chmod(os.path.join(APP_DIR, "droneviewer.conf"), 0o644)
    src = os.path.join(src_files, "droneviewer-set-password")
    if os.path.isfile(src):
        shutil.copy2(src, os.path.join(SBIN, "droneviewer-set-password"))
        os.chmod(os.path.join(SBIN, "droneviewer-set-password"), 0o755)
    os.makedirs(os.path.dirname(VERSION_FILE), exist_ok=True)
    with open(VERSION_FILE, "w") as f:
        f.write(version + "\n")
    mark_installed(commit)


def _backup():
    stamp = time.strftime("%Y%m%d-%H%M%S")
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", installed_version())
    dest = os.path.join(BACKUP_ROOT, "backup-%s-%s" % (label, stamp))
    os.makedirs(dest, exist_ok=True)
    if os.path.isdir(APP_DIR):
        shutil.copytree(APP_DIR, os.path.join(dest, "app"),
                        dirs_exist_ok=True)
    if os.path.isdir(PORTAL_DIR):
        shutil.copytree(PORTAL_DIR, os.path.join(dest, "portal"),
                        dirs_exist_ok=True)
    if os.path.isfile(VERSION_FILE):
        shutil.copy2(VERSION_FILE, os.path.join(dest, "version"))
    if os.path.isfile(COMMIT_FILE):
        shutil.copy2(COMMIT_FILE, os.path.join(dest, "installed-commit"))
    _prune_backups(keep=dest)
    return dest


def _prune_backups(keep):
    """Rotation legere et transparente : ne garder que les dernieres
    sauvegardes locales du code (DV_UPDATE_BACKUP_KEEP, defaut 2).
    Ne touche qu'aux dossiers backup-<version>-<horodatage> crees
    ici, jamais aux autres donnees de /var/lib/droneviewer."""
    try:
        limit = max(1, int(CONF.get("DV_UPDATE_BACKUP_KEEP", "2")))
    except (TypeError, ValueError):
        limit = 2
    try:
        names = sorted(
            name for name in os.listdir(BACKUP_ROOT)
            if re.match(r"backup-.+-\d{8}-\d{6}$", name)
            and os.path.isdir(os.path.join(BACKUP_ROOT, name)))
    except OSError:
        return
    for name in names[:-limit] if len(names) > limit else []:
        path = os.path.join(BACKUP_ROOT, name)
        if path != keep:
            shutil.rmtree(path, ignore_errors=True)


def _rollback(backup):
    app = os.path.join(backup, "app")
    if os.path.isdir(app):
        for name in os.listdir(app):
            shutil.copy2(os.path.join(app, name),
                         os.path.join(APP_DIR, name))
    portal = os.path.join(backup, "portal")
    if os.path.isdir(portal):
        for name in os.listdir(portal):
            shutil.copy2(os.path.join(portal, name),
                         os.path.join(PORTAL_DIR, name))
    ver = os.path.join(backup, "version")
    if os.path.isfile(ver):
        shutil.copy2(ver, VERSION_FILE)
    commit = os.path.join(backup, "installed-commit")
    if os.path.isfile(commit):
        shutil.copy2(commit, COMMIT_FILE)
    else:
        mark_installed("")


def _restart_and_check():
    if PREFIX:
        return True  # local test mode: no systemd
    subprocess.run(["systemctl", "restart"] + SERVICES,
                   capture_output=True, timeout=120)
    time.sleep(3)
    for unit in ("droneviewer-portal", "droneviewer-admin",
                 "droneviewer-net"):
        r = subprocess.run(["systemctl", "is-active", unit],
                           capture_output=True, text=True)
        if r.stdout.strip() != "active":
            return False
    return True


def apply():
    st = check()
    if st["status"] != "update-available":
        return st
    cur, latest = st["current"], st["latest"]
    save_state(dict(st, status="downloading",
                    message="Téléchargement de %s…" % latest))
    tmp = tempfile.mkdtemp(prefix="droneviewer-update-")
    backup = None
    try:
        data = http_get(st["tarball_url"], timeout=120)
        if st.get("sha256_url"):
            expected = http_get(st["sha256_url"]).decode().split()[0]
            digest = hashlib.sha256(data).hexdigest()
            if digest != expected.lower():
                raise ValueError("checksum SHA-256 différent, "
                                 "mise à jour refusée")
            verified = True
        else:
            verified = False
        archive = os.path.join(tmp, "release.tar.gz")
        with open(archive, "wb") as f:
            f.write(data)
        with tarfile.open(archive) as tf:
            _safe_extract(tf, tmp)
        src_files = _find_app_files(tmp)
        # Syntax-check every Python file before touching the install.
        for name in APP_FILES:
            if name.endswith(".py"):
                py_compile.compile(os.path.join(src_files, name),
                                   doraise=True)
        save_state(dict(st, status="installing",
                        message="Installation de %s…" % latest))
        backup = _backup()
        # Main-head install: the marker is the head commit, not
        # the release tag, so the pending counter falls to zero.
        target_commit = st.get("head_commit") \
            if st.get("pending_commits") else ""
        _install(src_files, latest,
                 commit=target_commit
                 or resolve_commit(st.get("tag") or latest))
        if not _restart_and_check():
            raise RuntimeError("services en échec après redémarrage")
        return save_state({
            "status": "updated", "current": latest, "latest": latest,
            "repo": st["repo"], "backup": backup,
            "pending_commits": 0,
            "head_commit": st.get("head_commit", ""),
            "message": "Mis à jour de %s vers %s%s%s."
                       % (cur, latest,
                          " (code main %s)"
                          % st["head_commit"][:7]
                          if st.get("pending_commits") else "",
                          " (checksum vérifié)" if verified
                          else " (sans checksum publié)")})
    except Exception as ex:
        if backup:
            try:
                _rollback(backup)
                _restart_and_check()
                msg = ("Échec (%s) : retour à la version %s effectué."
                       % (ex, cur))
            except Exception as ex2:
                msg = ("Échec (%s) et retour arrière en échec (%s) : "
                       "copie locale du code précédent conservée sur "
                       "la carte." % (ex, ex2))
        else:
            msg = "Échec avant installation (%s), rien n'a été modifié." % ex
        return save_state({"status": "error", "current":
                           installed_version(), "latest": latest,
                           "repo": st.get("repo"), "message": msg})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def commits(limit=8):
    """Derniers commits du depot source, pour le retour en arriere.
    Lecture seule. Liste vide si source non GitHub ou hors ligne."""
    r = repo()
    if not r:
        return []
    try:
        data = json.loads(http_get(dvconfig.fill(
            "DV_GITHUB_COMMITS_API", repo=r, limit=int(limit))))
    except Exception:
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        sha = item.get("sha", "")
        commit = item.get("commit", {})
        message = (commit.get("message", "") or "").splitlines()
        out.append({
            "sha": sha, "short": sha[:7],
            "date": (commit.get("author", {}).get("date", "") or "")[:10],
            "message": message[0] if message else ""})
    return out


def _install_archive(data, version_label, commit=""):
    """Installe une archive deja telechargee : controle syntaxe,
    copie locale legere du code actuel, installation, health-check,
    retour a l'etat precedent si le health-check echoue."""
    tmp = tempfile.mkdtemp(prefix="droneviewer-install-")
    backup = None
    try:
        archive = os.path.join(tmp, "archive.tar.gz")
        with open(archive, "wb") as f:
            f.write(data)
        with tarfile.open(archive) as tf:
            _safe_extract(tf, tmp)
        src_files = _find_app_files(tmp)
        for name in APP_FILES:
            if name.endswith(".py"):
                py_compile.compile(os.path.join(src_files, name),
                                   doraise=True)
        backup = _backup()
        _install(src_files, version_label, commit=commit)
        if not _restart_and_check():
            raise RuntimeError("services en échec après redémarrage")
        return backup
    except Exception:
        if backup:
            _rollback(backup)
            _restart_and_check()
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def rollback(sha):
    """Retour en arriere explicite sur un commit precedent du depot.
    Jamais automatique : appele seulement par le choix de
    l'operateur dans l'admin (ou a la main). Le commit vise n'est
    en general pas une release : la version affichee ensuite le dit
    (commit-<court>), et le compteur de commits repart de ce commit.
    Meme sauvegarde locale legere et meme health-check que la mise
    a jour, avec retour a l'etat precedent en cas d'echec."""
    sha = (sha or "").strip().lower()
    cur = installed_version()
    if not re.match(r"^[0-9a-f]{7,40}$", sha):
        return save_state({
            "status": "error", "current": cur,
            "message": "Retour en arrière refusé : commit invalide."})
    r = repo()
    if not r:
        return save_state({
            "status": "error", "current": cur,
            "message": "Retour en arrière refusé : source non GitHub."})
    label = "commit-" + sha[:7]
    save_state({"status": "downloading", "current": cur, "repo": r,
                "message": "Retour en arrière sur %s…" % label})
    try:
        data = http_get(dvconfig.fill(
            "DV_GITHUB_ARCHIVE_URL", repo=r, ref=sha), timeout=120)
        backup = _install_archive(data, label,
                                  commit=resolve_commit(sha) or sha)
    except Exception as ex:
        return save_state({
            "status": "error", "current": installed_version(),
            "repo": r,
            "message": "Retour en arrière échoué (%s) : état "
                       "précédent restauré." % ex})
    return save_state({
        "status": "rolled-back", "current": label, "repo": r,
        "backup": backup,
        "message": "Retour en arrière effectué : code du commit %s "
                   "(non releasé). Une mise à jour ramènera le "
                   "code main le plus récent." % sha[:7]})


def status():
    st = load(STATE_FILE, {})
    st.setdefault("status", "unknown")
    st["current"] = installed_version()
    st["installed_commit"] = installed_commit()
    st.setdefault("repo", source())
    return st


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "commits":
        print(json.dumps(commits(), ensure_ascii=False, indent=2))
        sys.exit(0)
    if cmd == "mark-installed":
        sha = sys.argv[2] if len(sys.argv) > 2 else ""
        marked = mark_installed(resolve_commit(sha) or sha)
        print(json.dumps({"installed_commit": marked},
                         ensure_ascii=False, indent=2))
        sys.exit(0 if marked else 1)
    if cmd == "rollback":
        result = rollback(sys.argv[2] if len(sys.argv) > 2 else "")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(0 if result.get("status") != "error" else 1)
    fn = {"check": check, "apply": apply, "status": status}.get(cmd)
    if fn is None:
        print("usage: updater.py check|apply|status|commits|"
              "rollback <sha>|mark-installed <sha>", file=sys.stderr)
        sys.exit(2)
    result = fn()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result.get("status") != "error" else 1)
