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
served by an HTTPS host chosen by the operator -- the form used
to test the update flow before the public repository exists. The
target form is the GitHub repository.
The repository is fixed by configuration, never by the web request.
HTTPS only, everywhere. GitHub form: only the hosts listed in
DV_GITHUB_ALLOWED_HOSTS (config/droneviewer.conf) are contacted,
redirects included. Manifest form: the manifest host itself and
those GitHub hosts, nothing else; the archive and checksum URLs
must stay on one of them. Downloads are size-bounded and streamed
to a file, extraction refuses links and special files. A release asset named droneviewer-<tag>.tar.gz with a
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
import fcntl
import hashlib
import http.client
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
import urllib.parse
import urllib.request

import dvconfig

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf

PREFIX = os.environ.get("DV_UPDATE_PREFIX", "")
CONFIG = PREFIX + "/etc/droneviewer/update.json"
VERSION_FILE = PREFIX + "/etc/droneviewer/version"
COMMIT_FILE = PREFIX + "/etc/droneviewer/installed-commit"
STATE_FILE = PREFIX + "/run/droneviewer/update-state.json"
LOCK_FILE = PREFIX + "/run/droneviewer/updater.lock"
INCOMPLETE_FILE = PREFIX + "/etc/droneviewer/update-incomplete"
APP_DIR = PREFIX + "/usr/local/lib/droneviewer"
PORTAL_DIR = PREFIX + "/usr/local/share/droneviewer/portal"
WIKI_DIR = PREFIX + "/usr/local/share/droneviewer/wiki"
ADMIN_ASSETS = PREFIX + "/usr/local/share/droneviewer/admin"
SBIN = PREFIX + "/usr/local/sbin"
BACKUP_ROOT = PREFIX + "/var/lib/droneviewer"
APP_FILES = ["dvconfig.py", "certmode.py", "debugjournal.py", "statusbar.py", "transcription.py", "subtitles.py", "audio_transcription.py", "image_analysis.py", "model3d.py", "request_origin.py",
             "gallery.py", "media_hls.py",
             "manager.py", "button.py", "bt_agent.py", "admin.py",
             "portal.py", "recorder.py", "relay.py", "demo.py",
             "analytics.py", "dlna.py", "silence_aac.py",
             "updater.py", "video.sh"]
PORTAL_FILES = ["index.html", "index-minimal.html", "style.css",
                "config.js", "header.jpg", "favicon.ico", "attente.mp4"]
BINARY_FILES = ["image-detector-armhf", "model3d-helper-armhf"]
SERVICES = ["droneviewer-net", "droneviewer-portal",
            "droneviewer-video", "droneviewer-analytics",
            "droneviewer-recorder", "droneviewer-image-analysis",
            "droneviewer-relay",
            "droneviewer-admin", "droneviewer-button",
            "droneviewer-bt-agent"]
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _fsync_dir(path):
    try:
        fd = os.open(path or ".", os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_write(path, data, mode=0o644):
    """Ecriture durable : temporaire dans le meme repertoire,
    fsync, os.replace, fsync du repertoire. Une coupure brutale
    laisse l'ancien ou le nouveau fichier, jamais un tronque."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    _fsync_dir(os.path.dirname(path))


def _atomic_copy(src, dest, mode=0o644):
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    tmp = "%s.tmp.%d" % (dest, os.getpid())
    with open(src, "rb") as fin, open(tmp, "wb") as fout:
        shutil.copyfileobj(fin, fout, 65536)
        fout.flush()
        os.fsync(fout.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, dest)
    _fsync_dir(os.path.dirname(dest))


class _UpdateLock:
    """Verrou flock non bloquant : une seule mise a jour ou un
    seul retour en arriere a la fois, meme si l'admin et un
    lancement a la main se croisent."""

    def __enter__(self):
        os.makedirs(os.path.dirname(LOCK_FILE), exist_ok=True)
        self._fd = os.open(LOCK_FILE, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self._fd)
            raise RuntimeError(
                "une mise a jour est deja en cours")
        return self

    def __exit__(self, *exc):
        fcntl.flock(self._fd, fcntl.LOCK_UN)
        os.close(self._fd)
        return False


def _mark_incomplete(label):
    """Pose avant de toucher a l'installation, retire seulement
    apres health-check reussi : si la carte coupe au milieu, le
    marqueur dit que l'etat installe n'est pas prouve."""
    _atomic_write(INCOMPLETE_FILE,
                  (label + "\n").encode(), 0o644)


def _clear_incomplete():
    try:
        os.unlink(INCOMPLETE_FILE)
    except OSError:
        pass
    _fsync_dir(os.path.dirname(INCOMPLETE_FILE))


def update_incomplete():
    try:
        with open(INCOMPLETE_FILE) as f:
            return f.read().strip()
    except OSError:
        return ""


def save_state(state):
    state["ts"] = int(time.time())
    _atomic_write(STATE_FILE,
                  json.dumps(state).encode(), 0o644)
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
        _atomic_write(COMMIT_FILE, (commit + "\n").encode(), 0o644)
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


def _allowed_hosts(extra=()):
    hosts = {h.strip().lower() for h in
             CONF.get("DV_GITHUB_ALLOWED_HOSTS", "").split(",")
             if h.strip()}
    hosts.update(h.lower() for h in extra if h)
    return hosts


def validate_url(url, extra_hosts=()):
    """HTTPS et hote autorise, sinon ValueError. Retourne l'URL."""
    parsed = urllib.parse.urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise ValueError("URL non HTTPS refusee : %s" % (url or "")[:80])
    if host not in _allowed_hosts(extra_hosts):
        raise ValueError("hote non autorise : %s" % host)
    return url


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """Chaque redirection est revalidee (HTTPS + hote autorise) :
    un manifeste ou GitHub ne peut pas renvoyer ailleurs."""

    def __init__(self, extra_hosts=()):
        self._extra = extra_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl, self._extra)
        return super().redirect_request(
            req, fp, code, msg, headers, newurl)


def _open(url, timeout, extra_hosts=()):
    validate_url(url, extra_hosts)
    req = urllib.request.Request(
        url, headers={"User-Agent": CONF["DV_USER_AGENT"] + "-updater",
                      "Accept": "application/vnd.github+json"})
    opener = urllib.request.build_opener(
        _CheckedRedirect(extra_hosts))
    return opener.open(req, timeout=timeout)


def http_get(url, timeout=20, max_bytes=None, extra_hosts=()):
    """Petit document (JSON, checksum) : borne, jamais illimite."""
    if max_bytes is None:
        max_bytes = dvconfig.get_int(
            "DV_UPDATE_MAX_JSON_BYTES", 2097152)
    with _open(url, timeout, extra_hosts) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("reponse trop grande (> %d octets)" % max_bytes)
    return data


def http_download(url, dest, timeout=120, extra_hosts=()):
    """Archive telechargee en flux vers un fichier, bornee,
    SHA-256 calcule au fil de l'eau. Retourne le digest."""
    max_bytes = dvconfig.get_int(
        "DV_UPDATE_MAX_ARCHIVE_BYTES", 67108864)
    digest = hashlib.sha256()
    total = 0
    with _open(url, timeout, extra_hosts) as resp, \
            open(dest, "wb") as f:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(
                    "archive trop grande (> %d octets)" % max_bytes)
            digest.update(chunk)
            f.write(chunk)
        f.flush()
        os.fsync(f.fileno())
    return digest.hexdigest()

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
    extra_hosts = []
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
        elif src.startswith("https://"):
            # Manifeste : hote choisi par l'operateur, HTTPS seul.
            # Archive et checksum doivent rester sur cet hote ou
            # sur un hote GitHub autorise, jamais ailleurs.
            manifest_host = urllib.parse.urlparse(src).hostname or ""
            extra_hosts = [manifest_host]
            rel = json.loads(http_get(src, extra_hosts=extra_hosts))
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
    if tarball:
        validate_url(tarball, extra_hosts)
    if sha_url:
        validate_url(sha_url, extra_hosts)
    available = newer_release or bool(pending)
    return save_state({
        "status": "update-available" if available else "up-to-date",
        "current": cur, "latest": latest, "tag": tag, "repo": r or src,
        "tarball_url": tarball, "sha256_url": sha_url,
        "extra_hosts": extra_hosts,
        "pending_commits": pending, "head_commit": head,
        "message": message})


def _safe_extract(tf, dest):
    """Extraction manuelle bornee : fichiers et repertoires
    seulement. Liens symboliques/durs, peripheriques, FIFO,
    chemins absolus ou remontants, nombre et tailles plafonnes :
    tout le reste fait echouer la mise a jour avant installation."""
    members = tf.getmembers()
    if len(members) > 5000:
        raise ValueError("archive suspecte : trop de fichiers")
    total = 0
    for member in members:
        name = member.name
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if name.startswith("/") or ".." in parts or not parts:
            raise ValueError("archive suspecte : %s" % name)
        if not (member.isfile() or member.isdir()):
            raise ValueError(
                "archive suspecte : lien ou fichier special %s" % name)
        if member.size > 67108864:
            raise ValueError("archive suspecte : fichier trop gros %s"
                             % name)
        total += member.size
        if total > 268435456:
            raise ValueError("archive suspecte : taille totale")
    dest = os.path.abspath(dest)
    for member in members:
        parts = [part for part in member.name.split("/")
                 if part not in ("", ".")]
        target = os.path.join(dest, *parts)
        if os.path.commonpath([dest, target]) != dest:
            raise ValueError("archive suspecte : %s" % member.name)
        if member.isdir():
            os.makedirs(target, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        source = tf.extractfile(member)
        if source is None:
            raise ValueError("archive illisible : %s" % member.name)
        with source, open(target, "wb") as f:
            shutil.copyfileobj(source, f, 65536)

def _find_app_files(root):
    """Locate roles/app/files inside the extracted release tree."""
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath.endswith(os.path.join("roles", "app", "files")) \
                and "admin.py" in filenames:
            return dirpath
    raise ValueError("roles/app/files introuvable dans l'archive")


def _require_file(path):
    if not os.path.isfile(path) or os.path.islink(path):
        raise FileNotFoundError(
            "fichier manquant dans l'archive : %s"
            % os.path.basename(path))
    return path


def _purge_pycache():
    """Bytecode perime : jamais reutilise apres installation ou
    retour en arriere, les sources font foi."""
    shutil.rmtree(os.path.join(APP_DIR, "__pycache__"),
                  ignore_errors=True)


def _repo_root(src_files):
    """Racine du depot extrait, depuis roles/app/files :
    files -> app -> roles -> racine (trois niveaux, pas quatre)."""
    return os.path.dirname(os.path.dirname(os.path.dirname(
        src_files)))


def _require_archive(src_files):
    """Verifie TOUT ce que l'installation va copier, avant la
    moindre copie : un fichier manquant echoue ici, sans
    demi-installation ni retour en arriere a faire."""
    repo_root = _repo_root(src_files)
    wiki_src = os.path.join(repo_root, "wiki")
    for name in APP_FILES:
        _require_file(os.path.join(src_files, name))
    for name in BINARY_FILES:
        _require_file(os.path.join(src_files, name))
    for name in PORTAL_FILES:
        _require_file(os.path.join(src_files, "portal", name))
    _require_file(os.path.join(src_files, "admin",
                               "analytics.html"))
    _require_file(os.path.join(src_files, "admin",
                               "three.min.js"))
    _require_file(os.path.join(wiki_src, "Home.md"))
    _require_file(os.path.join(repo_root, "config",
                               "droneviewer.conf"))
    _require_file(os.path.join(src_files,
                               "droneviewer-set-password"))
    return repo_root, wiki_src


def _install(src_files, version, commit=""):
    """Installe tout ou echoue : chaque fichier attendu doit
    etre present dans l'archive, chaque copie est atomique
    (temporaire + fsync + os.replace)."""
    repo_root, wiki_src = _require_archive(src_files)
    os.makedirs(APP_DIR, exist_ok=True)
    os.makedirs(SBIN, exist_ok=True)
    for name in APP_FILES:
        _atomic_copy(os.path.join(src_files, name),
                     os.path.join(APP_DIR, name), 0o755)
    for name in BINARY_FILES:
        _atomic_copy(os.path.join(src_files, name),
                     os.path.join(APP_DIR, name), 0o755)
    for name in PORTAL_FILES:
        _atomic_copy(
            os.path.join(src_files, "portal", name),
            os.path.join(PORTAL_DIR, name), 0o644)
    _atomic_copy(
        os.path.join(src_files, "admin", "analytics.html"),
        os.path.join(ADMIN_ASSETS, "analytics.html"), 0o644)
    _atomic_copy(
        os.path.join(src_files, "admin", "three.min.js"),
        os.path.join(ADMIN_ASSETS, "three.min.js"), 0o644)
    # Wiki embarque : pages .md et images du dossier wiki/ du depot,
    # pour une documentation complete et lisible hors ligne.
    os.makedirs(WIKI_DIR, exist_ok=True)
    for name in sorted(os.listdir(wiki_src)):
        if name.endswith(".md"):
            _atomic_copy(os.path.join(wiki_src, name),
                         os.path.join(WIKI_DIR, name), 0o644)
    images_src = os.path.join(wiki_src, "images")
    if os.path.isdir(images_src):
        for base, _dirs, files in os.walk(images_src):
            rel = os.path.relpath(base, images_src)
            dest_dir = os.path.join(WIKI_DIR, "images", rel)
            os.makedirs(dest_dir, exist_ok=True)
            for name in sorted(files):
                if os.path.splitext(name)[1].lower() in (
                        ".png", ".jpg", ".jpeg", ".gif", ".webp",
                        ".svg"):
                    _atomic_copy(os.path.join(base, name),
                                 os.path.join(dest_dir, name), 0o644)
    # Configuration unique de la version : installee a cote du code.
    # Les surcharges operateur /etc/droneviewer/droneviewer.conf et
    # les reglages enregistres (social.json...) ne sont pas touches.
    _atomic_copy(
        os.path.join(repo_root, "config", "droneviewer.conf"),
        os.path.join(APP_DIR, "droneviewer.conf"), 0o644)
    # Exemple .env sans valeurs seulement ; le vrai .env personnel
    # de l'operateur n'est ni lu, ni copie, ni ecrase.
    env_example = os.path.join(repo_root, ".env.example")
    if os.path.isfile(env_example):
        _atomic_copy(env_example, PREFIX + "/etc/droneviewer/.env.example",
                     0o644)
    _atomic_copy(
        os.path.join(src_files, "droneviewer-set-password"),
        os.path.join(SBIN, "droneviewer-set-password"), 0o755)
    _purge_pycache()
    _atomic_write(VERSION_FILE, (version + "\n").encode(), 0o644)
    mark_installed(commit)

def _backup():
    stamp = time.strftime("%Y%m%d-%H%M%S")
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", installed_version())
    dest = os.path.join(BACKUP_ROOT, "backup-%s-%s" % (label, stamp))
    os.makedirs(dest, exist_ok=True)
    if os.path.isdir(APP_DIR):
        shutil.copytree(
            APP_DIR, os.path.join(dest, "app"), dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(".env", ".env.*"))
    if os.path.isdir(PORTAL_DIR):
        shutil.copytree(PORTAL_DIR, os.path.join(dest, "portal"),
                        dirs_exist_ok=True)
    if os.path.isdir(WIKI_DIR):
        shutil.copytree(WIKI_DIR, os.path.join(dest, "wiki"),
                        dirs_exist_ok=True)
    if os.path.isdir(ADMIN_ASSETS):
        shutil.copytree(ADMIN_ASSETS, os.path.join(dest, "admin"),
                        dirs_exist_ok=True)
    set_password = os.path.join(SBIN, "droneviewer-set-password")
    if os.path.isfile(set_password):
        shutil.copy2(set_password,
                     os.path.join(dest, "droneviewer-set-password"))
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


def _restore_tree(src, dest):
    """Restauration recursive atomique fichier par fichier,
    __pycache__ exclu : le bytecode de la version fautive ne
    doit jamais survivre au retour en arriere."""
    if not os.path.isdir(src):
        return
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        rel = os.path.relpath(dirpath, src)
        for name in filenames:
            if name.endswith((".pyc", ".pyo")):
                continue
            target = os.path.join(dest, rel, name) \
                if rel != "." else os.path.join(dest, name)
            mode = 0o755 if target.startswith(APP_DIR) or \
                target.startswith(SBIN) else 0o644
            _atomic_copy(os.path.join(dirpath, name), target, mode)


def _rollback(backup):
    _restore_tree(os.path.join(backup, "app"), APP_DIR)
    _restore_tree(os.path.join(backup, "portal"), PORTAL_DIR)
    _restore_tree(os.path.join(backup, "wiki"), WIKI_DIR)
    _restore_tree(os.path.join(backup, "admin"), ADMIN_ASSETS)
    set_password = os.path.join(backup, "droneviewer-set-password")
    if os.path.isfile(set_password):
        _atomic_copy(set_password,
                     os.path.join(SBIN, "droneviewer-set-password"),
                     0o755)
    _purge_pycache()
    ver = os.path.join(backup, "version")
    if os.path.isfile(ver):
        _atomic_copy(ver, VERSION_FILE, 0o644)
    commit = os.path.join(backup, "installed-commit")
    if os.path.isfile(commit):
        _atomic_copy(commit, COMMIT_FILE, 0o644)
    else:
        mark_installed("")


def _http_status(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        resp.read(65536)
        return resp.status
    except OSError:
        return 0
    finally:
        conn.close()


def _health_check(include_net=True):
    """Services actifs ET reponses HTTP reelles : portail,
    admin (401 sans mot de passe = vivant), API video locale."""
    units = ["droneviewer-portal", "droneviewer-admin",
             "droneviewer-video"]
    if include_net:
        units.append("droneviewer-net")
    for unit in units:
        r = subprocess.run(["systemctl", "is-active", unit],
                           capture_output=True, text=True)
        if r.stdout.strip() != "active":
            return False
    if _http_status(dvconfig.get_int("DV_PORTAL_PORT", 80),
                    "/api/state.json") != 200:
        return False
    if _http_status(dvconfig.get_int("DV_ADMIN_PORT", 8080),
                    "/") not in (200, 401):
        return False
    engine = "go2rtc"
    try:
        with open(PREFIX + "/etc/droneviewer/config.json") as f:
            engine = json.load(f).get("video_engine", "go2rtc")
    except Exception:
        pass
    if engine == "go2rtc" and _http_status(
            dvconfig.get_int("DV_GO2RTC_PORT", 1984),
            "/api/streams") != 200:
        return False
    return True


def _restart_services(services, timeout=60):
    """Redemarrage borne : un systemctl qui pend doit declencher le
    retour arriere, pas pendre la mise a jour avec lui."""
    try:
        subprocess.run(["systemctl", "restart"] + services,
                       capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return True


def _restart_and_check():
    if PREFIX:
        return True  # local test mode: no systemd
    # Etage : les services applicatifs d'abord, le reseau en dernier
    # et seul. Redemarrer le gestionnaire Wi-Fi en meme temps que
    # tout le reste rend la carte invisible de partout si la radio
    # met du temps a revenir (disparition du 2026-12-30 pendant un
    # deploiement, cause non tranchee : alimentation, gel ou radio).
    app_services = [s for s in SERVICES if s != "droneviewer-net"]
    if not _restart_services(app_services):
        return False
    for _attempt in range(10):
        time.sleep(2)
        if _health_check(include_net=False):
            break
    else:
        return False
    if not _restart_services(["droneviewer-net"], timeout=90):
        return False
    for _attempt in range(15):
        time.sleep(2)
        if _health_check():
            return True
    return False

def _recheck_after_install(success_message, backup=None):
    """Relance une verification apres installation reussie.

    Le compteur affiche ensuite le resultat reel de cette nouvelle
    recherche, normalement zero, au lieu de garder l'ancien nombre
    de commits qui etaient en attente avant la mise a jour.
    """
    checked = check()
    if checked.get("status") == "error":
        return save_state({
            "status": "updated",
            "current": installed_version(),
            "latest": checked.get("latest", ""),
            "repo": checked.get("repo", ""),
            "backup": backup,
            "pending_commits": checked.get("pending_commits"),
            "head_commit": checked.get("head_commit", ""),
            "message": success_message
                       + " Vérification relancée impossible : "
                       + checked.get("message", "état inconnu")})
    pending = checked.get("pending_commits")
    if pending == 0:
        detail = (" Vérification relancée : déjà à jour, "
                  "0 commit en attente.")
    elif pending:
        detail = (" Vérification relancée : %d commit(s) "
                  "en attente." % pending)
    else:
        detail = " Vérification relancée : " + checked.get(
            "message", "état inconnu")
    return save_state(dict(
        checked,
        status=("update-available" if pending else "up-to-date"),
        backup=backup,
        message=success_message + detail))


def apply():
    try:
        with _UpdateLock():
            return _apply_locked()
    except RuntimeError as ex:
        return save_state({"status": "error",
                           "current": installed_version(),
                           "message": str(ex)})


def _apply_locked():
    st = check()
    if st["status"] != "update-available":
        return st
    cur, latest = st["current"], st["latest"]
    save_state(dict(st, status="downloading",
                    message="Téléchargement de %s…" % latest))
    tmp = tempfile.mkdtemp(prefix="droneviewer-update-")
    backup = None
    try:
        archive = os.path.join(tmp, "release.tar.gz")
        digest = http_download(
            st["tarball_url"], archive, timeout=120,
            extra_hosts=st.get("extra_hosts") or ())
        if st.get("sha256_url"):
            expected = http_get(
                st["sha256_url"], max_bytes=4096,
                extra_hosts=st.get("extra_hosts") or ()
            ).decode().split()[0]
            if digest != expected.lower():
                raise ValueError("checksum SHA-256 différent, "
                                 "mise à jour refusée")
            verified = True
        else:
            verified = False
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
        _mark_incomplete("mise a jour vers %s" % latest)
        # Main-head install: the marker is the head commit, not
        # the release tag, so the pending counter falls to zero.
        target_commit = st.get("head_commit") \
            if st.get("pending_commits") else ""
        _install(src_files, latest,
                 commit=target_commit
                 or resolve_commit(st.get("tag") or latest))
        if not _restart_and_check():
            raise RuntimeError("services en échec après redémarrage")
        _clear_incomplete()
        return _recheck_after_install(
            "Mis à jour de %s vers %s%s%s."
            % (cur, latest,
               " (code main %s)" % st["head_commit"][:7]
               if st.get("pending_commits") else "",
               " (checksum vérifié)" if verified
               else " (sans checksum publié)"),
            backup=backup)
    except Exception as ex:
        if backup:
            try:
                _rollback(backup)
                if not _restart_and_check():
                    raise RuntimeError(
                        "health-check en échec après retour")
                _clear_incomplete()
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


def _install_archive(archive, version_label, commit=""):
    """Installe une archive deja telechargee (chemin de fichier) :
    controle syntaxe, copie locale legere du code actuel,
    marqueur incomplet, installation, health-check, retour a
    l'etat precedent si le health-check echoue."""
    tmp = tempfile.mkdtemp(prefix="droneviewer-install-")
    backup = None
    try:
        with tarfile.open(archive) as tf:
            _safe_extract(tf, tmp)
        src_files = _find_app_files(tmp)
        for name in APP_FILES:
            if name.endswith(".py"):
                py_compile.compile(
                    _require_file(os.path.join(src_files, name)),
                    doraise=True)
        backup = _backup()
        _mark_incomplete("installation %s" % version_label)
        _install(src_files, version_label, commit=commit)
        if not _restart_and_check():
            raise RuntimeError("services en échec après redémarrage")
        _clear_incomplete()
        return backup
    except Exception:
        if backup:
            _rollback(backup)
            if _restart_and_check():
                _clear_incomplete()
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def rollback(sha):
    try:
        with _UpdateLock():
            return _rollback_locked(sha)
    except RuntimeError as ex:
        return save_state({"status": "error",
                           "current": installed_version(),
                           "message": str(ex)})


def _rollback_locked(sha):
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
    tmp = tempfile.mkdtemp(prefix="droneviewer-rollback-")
    try:
        archive = os.path.join(tmp, "archive.tar.gz")
        http_download(dvconfig.fill(
            "DV_GITHUB_ARCHIVE_URL", repo=r, ref=sha),
            archive, timeout=120)
        backup = _install_archive(archive, label,
                                  commit=resolve_commit(sha) or sha)
    except Exception as ex:
        return save_state({
            "status": "error", "current": installed_version(),
            "repo": r,
            "message": "Retour en arrière échoué (%s) : état "
                       "précédent restauré." % ex})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return _recheck_after_install(
        "Retour en arrière effectué : code du commit %s "
        "(non releasé). Une mise à jour ramènera le code main "
        "le plus récent." % sha[:7],
        backup=backup)


def status():
    st = load(STATE_FILE, {})
    st.setdefault("status", "unknown")
    st["current"] = installed_version()
    st["installed_commit"] = installed_commit()
    incomplete = update_incomplete()
    if incomplete:
        st["incomplete"] = incomplete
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
