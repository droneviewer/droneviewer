"""Adresse réellement appelée par le navigateur.

Les liens affichés par le portail et l'administration doivent
rester cohérents avec l'URL utilisée pour arriver sur la carte :
nom local, adresse IP, autre nom ou futur domaine. L'en-tête
Host vient du navigateur, donc il est validé strictement avant
d'être remis dans une page. Un Host invalide ne produit jamais
un lien : l'appelant fournit alors son adresse de repli locale.
"""
import ipaddress
import re

_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_client_ip(value):
    """Adresse cliente lisible, IPv4-mappée ramenée en IPv4.

    L'écoute double pile présente les clients IPv4 sous la
    forme ::ffff:192.168.50.27, et le relais local du portail
    sous ::ffff:127.0.0.1. Sans cette normalisation, la boucle
    locale n'est plus reconnue et l'origine appelée transmise
    par le portail est ignorée.
    """
    try:
        address = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return str(value).strip()
    if address.version == 6 and address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return address.compressed


def is_loopback(value):
    try:
        return ipaddress.ip_address(
            normalize_client_ip(value)).is_loopback
    except ValueError:
        return False


def _valid_port(value):
    try:
        port = int(value)
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def parse_host(value):
    """Valide un en-tête Host.

    Retourne (hôte prêt pour une URL, nom sans crochets, port
    explicite ou None), ou None si la valeur est inutilisable.
    """
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    if not value or len(value) > 270:
        return None
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127
           for c in value):
        return None

    explicit_port = None
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            return None
        hostname = value[1:end]
        rest = value[end + 1:]
        if rest:
            if not rest.startswith(":"):
                return None
            explicit_port = _valid_port(rest[1:])
            if explicit_port is None:
                return None
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            return None
        if address.version != 6:
            return None
        return "[%s]" % address.compressed, address.compressed, explicit_port

    if value.count(":") > 1:
        return None
    hostname = value
    if ":" in value:
        hostname, raw_port = value.rsplit(":", 1)
        explicit_port = _valid_port(raw_port)
        if explicit_port is None:
            return None
    hostname = hostname.rstrip(".")
    if not hostname or len(hostname) > 253 or ".." in hostname:
        return None
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        labels = hostname.split(".")
        if any(not _HOST_LABEL.fullmatch(label) for label in labels):
            return None
    else:
        if address.version != 4:
            return None
        hostname = str(address)
    return hostname, hostname, explicit_port


def format_origin(scheme, url_host, port):
    """Origine sans chemin, port par défaut omis."""
    if scheme not in _DEFAULT_PORTS:
        return None
    parsed = parse_host(url_host)
    port = _valid_port(port)
    if parsed is None or port is None:
        return None
    suffix = "" if port == _DEFAULT_PORTS[scheme] else ":%d" % port
    return "%s://%s%s" % (scheme, parsed[0], suffix)


def called_base(scheme, host_header, server_port, fallback_host,
                via_portal=False):
    """Base validée de la requête en cours.

    Le port explicite de l'URL appelée prime ; sinon le port
    d'écoute qui a reçu la requête donne le port appelé.
    """
    if scheme not in _DEFAULT_PORTS:
        scheme = "http"
    parsed = parse_host(host_header)
    if parsed is None:
        parsed = parse_host(fallback_host)
    if parsed is None:
        return None
    url_host, hostname, explicit_port = parsed
    port = explicit_port or _valid_port(server_port)
    if port is None:
        return None
    return {
        "scheme": scheme,
        "host": url_host,
        "hostname": hostname,
        "port": port,
        "origin": format_origin(scheme, url_host, port),
        "via_portal": bool(via_portal),
    }


def links(base, portal_port=80, admin_port=8080, https_port=443):
    """Liens portail, admin, récupération et masque cohérents.

    Via le portail, l'administration reste sous /admin sur la
    même origine. En direct sur le port d'administration, elle
    est à la racine et le portail garde le même nom appelé.
    """
    if not base:
        return {}
    origin = base["origin"]
    direct_admin = (not base.get("via_portal")
                    and base["port"] == _valid_port(admin_port)
                    and base["scheme"] == "http")
    if direct_admin:
        portal = format_origin(base["scheme"], base["host"],
                               portal_port) + "/"
        admin = origin + "/"
    else:
        portal = origin + "/"
        admin = origin + "/admin"
    https_origin = format_origin("https", base["host"], https_port)
    return {
        "origin": origin,
        "portal": portal,
        "mask": portal,
        "admin": admin,
        "recovery": origin + "/recovery",
        "recovery_change": origin + "/recovery/change",
        "https_portal": https_origin + "/",
        "https_mask": https_origin + "/",
        "https_admin": https_origin + "/admin",
        "https_recovery": https_origin + "/recovery",
    }
