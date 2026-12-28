#!/usr/bin/env python3
"""droneviewer recorder: background capture of the live stream to SD.

Calm/live partitioning : settings, gallery, viewing and download
happen after the session; capture itself runs at idle priority during
the stream and must never penalise the live viewers. It pulls MP4
segments from the local go2rtc API (no transcoding, H.264 as received)
and writes them to the DLNA media directory. Quota is dynamic:
min(admin quota, 70% of the real SD size detected at runtime), FIFO
retention by video count, system reserve kept free, recording stops
rather than filling the disk.

Subtitles follow SD recording: each closed segment gets a
same-name WebVTT (.vtt) sidecar looping the context known on the board,
teletext style -- date and clock, place and coordinates when an
invitation session provides them, stream format, Wi-Fi mode,
spectators, relay host, temperature. No speech transcription is
attempted on the board. If the operator also allows it, volunteer
spectator browsers transcribe the stream audio track (never their
microphone) and send final phrases back in bounded batches; all
transcriptions merge, deduplicated, into this same single WebVTT file,
with context pages filling the silences.
"""
import http.client
import json
import os
import shutil
import socket
import subprocess
import threading
import time

import dvconfig
import transcription

CONF = dvconfig.CONF  # URL/parametres : config/droneviewer.conf

MEDIA = CONF["DV_MEDIA_DIR"]
CONFIG = CONF["DV_ETC_DIR"] + "/recording.json"
GO2RTC = ("127.0.0.1", dvconfig.get_int("DV_GO2RTC_PORT", 1984))
RESERVE = 512 * 1024 * 1024  # system reserve, never touched


def log(*a):
    print("droneviewer-recorder:", *a, flush=True)


def load_config():
    cfg = {"enabled": False, "quota_gb": 0, "max_videos": 50,
           "segment_sec": 120, "subtitles": True}
    try:
        with open(CONFIG) as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    if cfg.get("enabled"):
        cfg["subtitles"] = True
    return cfg


def sd_total():
    st = os.statvfs(MEDIA)
    return st.f_bsize * st.f_blocks


def quota_bytes(cfg):
    cap = int(sd_total() * 0.70)
    admin = int(float(cfg.get("quota_gb") or 0) * 1e9)
    return min(cap, admin) if admin > 0 else cap


def videos():
    out = []
    try:
        names = os.listdir(MEDIA)
    except OSError:
        return out
    for n in names:
        if n.endswith(".mp4") and not n.endswith(".part.mp4") \
                and not n.startswith("demo-"):
            p = os.path.join(MEDIA, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append((st.st_mtime, st.st_size, n))
    return sorted(out)


def enforce_quota(cfg):
    """FIFO: oldest out first, by count then by quota bytes."""
    vids = videos()
    max_v = int(cfg.get("max_videos") or 0)
    while max_v > 0 and len(vids) > max_v:
        old = vids.pop(0)
        try:
            os.unlink(os.path.join(MEDIA, old[2]))
            _unlink_sidecar(old[2])
            log("fifo count: removed", old[2])
        except OSError:
            pass
    quota = quota_bytes(cfg)
    # Le segment en cours compte dans le quota : on evince les
    # plus anciennes avant de remplir la SD, pas apres.
    total = sum(v[1] for v in vids) + part_bytes()
    while vids and total > quota:
        old = vids.pop(0)
        try:
            os.unlink(os.path.join(MEDIA, old[2]))
            _unlink_sidecar(old[2])
            total -= old[1]
            log("fifo quota: removed", old[2])
        except OSError:
            pass
    return total, quota


_demo_cache = {"ts": 0.0, "active": False}


def demo_active():
    """True while the admin demo loop is the producer on the DrVr stream.

    The demo must never be recorded: left looping it would fill the
    gallery with 2-minute segments and FIFO-evict real recordings.
    Cached 5 s; a real stream makes the demo yield within ~5 s,
    so recording only starts a few seconds late in that case.
    """
    now = time.time()
    if now - _demo_cache["ts"] < 5:
        return _demo_cache["active"]
    try:
        r = subprocess.run(
            ["systemctl", "is-active", "droneviewer-demo.service"],
            capture_output=True, text=True, timeout=5)
        active = r.stdout.strip() == "active"
    except Exception:
        # Incertain = ferme : ne jamais enregistrer une demo
        # possible faute de pouvoir verifier.
        active = True
    _demo_cache.update(ts=now, active=active)
    return active


def _unlink_sidecar(video_name):
    """Le WebVTT suit sa video, y compris en rotation FIFO.
    L'ancien .srt eventuel suit aussi, pour les segments
    enregistres avant le passage a WebVTT."""
    if video_name.endswith(".mp4"):
        for ext in (".vtt", ".srt"):
            try:
                os.unlink(os.path.join(MEDIA, video_name[:-4] + ext))
            except OSError:
                pass
        shutil.rmtree(os.path.join(MEDIA, video_name[:-4]),
                      ignore_errors=True)


def _json_file(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _stream_context():
    """Format du flux et spectateurs, lus une fois au depart.

    Lecture locale bornee de l'API du moteur ; tout echec rend
    un contexte vide, le sous-titre dira simplement moins.
    """
    out = {"codec": "", "audio": "", "viewers": None}
    try:
        conn = http.client.HTTPConnection(*GO2RTC, timeout=2)
        conn.request("GET", "/api/streams")
        data = json.loads(conn.getresponse().read() or b"{}")
        conn.close()
    except Exception:
        return out
    stream = data.get(CONF["DV_STREAM_NAME"]) or {}
    consumers = stream.get("consumers") or []
    out["viewers"] = sum(
        1 for c in consumers
        if "webrtc" in str(c.get("format_name", "")))
    producers = stream.get("producers") or []
    if producers:
        for recv in producers[0].get("receivers") or []:
            codec = recv.get("codec") or {}
            name = str(codec.get("codec_name", "")).upper()
            if codec.get("width") and codec.get("height"):
                out["codec"] = "%s %sx%s" % (
                    name or "video", codec["width"], codec["height"])
            elif name and not out["audio"]:
                out["audio"] = name
    return out


def subtitle_context(name, started):
    """Contexte du segment, sans adresse, SSID ni identifiant.

    Lieu et coordonnees ne viennent que d'une session
    d'invitation encore active, ou l'operateur les a lui-meme
    places ; sinon le sous-titre dit qu'ils ne sont pas
    renseignes plutot que d'inventer une position.
    """
    state = _json_file(CONF["DV_RUN_DIR"] + "/state.json")
    social = _json_file(CONF["DV_SOCIAL_FILE"])
    if not social.get("id") or social.get("expires", 0) <= started:
        social = {}
    relay = _json_file(CONF["DV_RUN_DIR"] + "/relay-state.json")
    temp = None
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            temp = round(int(f.read().strip()) / 1000.0, 1)
    except Exception:
        pass
    ctx = {
        "name": name,
        "started": started,
        "mode": state.get("mode") or "",
        "ap_clients": state.get("ap_clients"),
        "place": str(social.get("place_name") or "").strip(),
        "pseudo": str(social.get("pseudo") or "").strip(),
        "lat": social.get("lat"),
        "lon": social.get("lon"),
        "relay_state": str(relay.get("state") or ""),
        "relay_host": str(relay.get("host") or ""),
        "temp_c": temp,
    }
    ctx.update(_stream_context())
    return ctx


VTT_CUE_SETTINGS = "line:92% position:50% align:center"


def _vtt_time(seconds):
    seconds = max(0.0, float(seconds))
    whole = int(seconds)
    return "%02d:%02d:%02d.%03d" % (
        whole // 3600, (whole // 60) % 60, whole % 60,
        int(round((seconds - whole) * 1000)) % 1000)


def _subtitle_pages(ctx, elapsed, duration, written):
    """Pages teletext en boucle, deux lignes par page."""
    started = ctx["started"]
    clock = time.strftime("%H:%M:%S", time.localtime(started + elapsed))
    date = time.strftime("%d/%m/%Y", time.localtime(started))
    begin = time.strftime("%H:%M:%S", time.localtime(started))
    pages = [
        ("droneviewer — %s" % date,
         "Heure %s · début %s" % (clock, begin)),
    ]
    if ctx.get("place") or ctx.get("pseudo"):
        pages.append((
            ctx.get("place") or "Session de vol",
            ("avec %s" % ctx["pseudo"]) if ctx.get("pseudo")
            else "lieu de la session"))
    try:
        lat = float(ctx["lat"])
        lon = float(ctx["lon"])
        pages.append(("Coordonnées du lieu",
                      "%.6f, %.6f" % (lat, lon)))
    except (TypeError, ValueError, KeyError):
        pages.append(("Coordonnées du lieu",
                      "non renseignées pour ce segment"))
    flux = ctx.get("codec") or "format non relevé"
    if ctx.get("audio"):
        flux += " · audio " + ctx["audio"]
    debit = ""
    if duration > 0 and written > 0:
        debit = "débit moyen %.1f Mbit/s" % (
            written * 8.0 / duration / 1e6)
    pages.append(("Flux enregistré : " + flux,
                  debit or "segment %s" % ctx["name"]))
    modes = {"client": "Wi-Fi cliente", "ap": "point d'accès",
             "ap_client": "point d'accès + cliente"}
    mode = modes.get(ctx.get("mode"), "mode Wi-Fi inconnu")
    if isinstance(ctx.get("ap_clients"), int):
        mode += " · %d spectateur(s) AP" % ctx["ap_clients"]
    elif ctx.get("viewers") is not None:
        mode += " · %d spectateur(s)" % ctx["viewers"]
    pages.append((mode, "segment %s" % ctx["name"]))
    if ctx.get("relay_host"):
        pages.append(("Relais RTMP : " + ctx["relay_host"],
                      ctx.get("relay_state") or "état inconnu"))
    if ctx.get("temp_c") is not None:
        pages.append(("Carte : %.1f °C au départ" % ctx["temp_c"],
                      "enregistrement sans transcodage"))
    return pages


def build_vtt(ctx, duration, written, spoken=None):
    """Sous-titre WebVTT unique : phrases transcrites par les
    navigateurs spectateurs volontaires a leur instant, pages
    de contexte teletext toutes les 4 secondes dans les
    silences. Sans transcription, boucle de contexte seule."""
    duration = max(1.0, float(duration))
    started = ctx["started"]
    timeline = []
    for cue in spoken or []:
        begin = max(0.0, cue["start"] - started)
        finish = min(duration, cue["end"] - started)
        if finish > begin:
            timeline.append((begin, finish, cue["text"], None))
    timeline.sort()
    # Pas de chevauchement : une phrase qui commence pendant la
    # precedente attend sa fin, sans depasser le segment.
    merged = []
    for begin, finish, text, _ in timeline:
        if merged and begin < merged[-1][1]:
            begin = merged[-1][1]
            finish = max(finish, min(duration, begin + 1.0))
        if begin < duration and finish > begin:
            merged.append((begin, min(duration, finish), text, None))
    cues = []
    index = 1
    elapsed = 0.0
    page_no = 0
    pos = 0
    while elapsed < duration:
        if pos < len(merged) and merged[pos][0] <= elapsed + 0.01:
            begin, finish, text, _ = merged[pos]
            pos += 1
            cues.append("%s --> %s %s\n%s\n" % (
                _vtt_time(elapsed), _vtt_time(finish),
                VTT_CUE_SETTINGS, text))
            index += 1
            elapsed = finish
            continue
        next_spoken = merged[pos][0] if pos < len(merged) else duration
        end = min(duration, elapsed + 4.0, next_spoken)
        if end <= elapsed:
            end = min(duration, elapsed + 0.5)
        pages = _subtitle_pages(ctx, elapsed, duration, written)
        page = pages[page_no % len(pages)]
        page_no += 1
        cues.append("%s --> %s %s\n%s\n%s\n" % (
            _vtt_time(elapsed), _vtt_time(end),
            VTT_CUE_SETTINGS, page[0], page[1]))
        index += 1
        elapsed = end
    return "WEBVTT\n\n" + "\n".join(cues)


def write_subtitles(video_path, ctx, duration, written):
    """Ecrit le WebVTT a cote de la video, atomiquement."""
    vtt_path = video_path[:-4] + ".vtt"
    tmp = vtt_path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            spoken = transcription.cues_between(
                ctx["started"], ctx["started"] + duration)
            f.write(build_vtt(ctx, duration, written, spoken))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, vtt_path)
        log("subtitles", os.path.basename(vtt_path))
        return True
    except OSError as e:
        log("subtitles error", type(e).__name__)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def cleanup_orphan_parts(max_age_sec=None):
    """Segments .part orphelins (coupure, redemarrage) : supprimes
    au demarrage, puis quand ils sont trop vieux pour etre le
    segment en cours. Ils ne comptent ni en galerie ni en DLNA."""
    removed = 0
    try:
        names = os.listdir(MEDIA)
    except OSError:
        return 0
    now = time.time()
    for name in names:
        if not name.endswith(".part.mp4"):
            continue
        path = os.path.join(MEDIA, name)
        try:
            if max_age_sec is not None and \
                    now - os.path.getmtime(path) < max_age_sec:
                continue
            os.unlink(path)
            removed += 1
        except OSError:
            pass
    if removed:
        log("orphan .part removed:", removed)
    return removed


def part_bytes():
    total = 0
    try:
        for name in os.listdir(MEDIA):
            if name.endswith(".part.mp4"):
                try:
                    total += os.path.getsize(os.path.join(MEDIA, name))
                except OSError:
                    pass
    except OSError:
        pass
    return total


def producer_active():
    try:
        conn = http.client.HTTPConnection(*GO2RTC, timeout=5)
        conn.request("GET", "/api/streams")
        data = json.loads(conn.getresponse().read() or b"{}")
        conn.close()
        return bool((data.get(CONF["DV_STREAM_NAME"]) or {}).get("producers")) \
            and not demo_active()
    except Exception:
        return False


def _stop_reason():
    """Raison de fermer le segment en cours, ou chaine vide.

    Le segment ne doit pas rester invisible jusqu'a sa duree
    nominale quand le flux s'arrete, quand l'operateur decoche
    l'enregistrement ou quand le moteur bascule. Deux controles
    consecutifs evitent de fermer sur un hoquet de l'API locale.
    """
    if not load_config().get("enabled"):
        return "recording disabled"
    if demo_active():
        return "demo started"
    return ""


def record_segment(cfg):
    seg = max(15, min(300, int(cfg.get("segment_sec") or 120)))
    name = time.strftime("drone-%Y%m%d-%H%M%S.mp4")
    part = os.path.join(MEDIA, name[:-4] + ".part.mp4")
    final = os.path.join(MEDIA, name)
    cleanup_orphan_parts(max_age_sec=seg + 180)
    started = time.time()
    started_mono = time.monotonic()
    sub_ctx = (subtitle_context(name, started)
               if cfg.get("subtitles") else None)
    conn = http.client.HTTPConnection(*GO2RTC, timeout=seg + 30)
    state = {"written": 0, "error": None, "reserve": False}
    stop = threading.Event()

    def reader(resp):
        since_check = 0
        try:
            with open(part, "wb") as f:
                while not stop.is_set():
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    # Bounded, live-first: if the SD stalls, this
                    # write blocks only the recorder, never the
                    # viewers; the socket buffer drops recording
                    # data, not live data.
                    f.write(chunk)
                    state["written"] += len(chunk)
                    since_check += len(chunk)
                    if since_check >= 4194304:
                        since_check = 0
                        if shutil.disk_usage(MEDIA).free < RESERVE:
                            state["reserve"] = True
                            break
                if state["written"] > 65536:
                    # fsync en fin de segment seulement : durable
                    # apres coupure, sans ralentir l'ecriture du flux.
                    f.flush()
                    os.fsync(f.fileno())
        except Exception as e:
            # Fermeture volontaire par le fil de surveillance :
            # l'erreur de lecture qui suit n'est pas un echec du
            # segment, le partiel deja recu doit etre conserve.
            if not stop.is_set():
                state["error"] = e

    try:
        conn.request(
            "GET", "/api/stream.mp4?src=%s&duration=%d"
            % (CONF["DV_STREAM_NAME"], seg))
        resp = conn.getresponse()
        if resp.status != 200:
            log("go2rtc mp4 HTTP", resp.status)
            return False
        log("recording", name, "segment", seg, "s")
        worker = threading.Thread(target=reader, args=(resp,),
                                  daemon=True)
        worker.start()
        deadline = time.monotonic() + seg + 30
        missing = 0
        reason = ""
        while worker.is_alive() and time.monotonic() < deadline:
            worker.join(2)
            if not worker.is_alive():
                break
            reason = _stop_reason()
            if reason:
                break
            if producer_active():
                missing = 0
            else:
                missing += 1
                if missing >= 2:
                    reason = "stream stopped"
                    break
        if worker.is_alive():
            if not reason:
                reason = "segment timeout"
            log("closing segment:", reason)
            stop.set()
            try:
                if conn.sock is not None:
                    conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()
            worker.join(10)
    except Exception as e:
        state["error"] = e
    finally:
        conn.close()
    if state["reserve"]:
        log("reserve reached, stopping segment")
    if state["error"] is not None:
        log("segment error", repr(state["error"]))
    written = state["written"]
    if written > 65536:
        os.replace(part, final)
        try:
            dfd = os.open(MEDIA, os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        log("recorded", name, written, "bytes")
        if sub_ctx is not None:
            write_subtitles(final, sub_ctx,
                            time.monotonic() - started_mono, written)
        enforce_quota(cfg)
        return True
    try:
        os.unlink(part)
    except OSError:
        pass
    return False


def main():
    os.makedirs(MEDIA, exist_ok=True)
    cleanup_orphan_parts()  # aucun segment en cours au demarrage
    log("started, media", MEDIA)
    while True:
        cfg = load_config()
        if not cfg.get("enabled"):
            time.sleep(10)
            continue
        if not producer_active():
            time.sleep(3)
            continue
        if shutil.disk_usage(MEDIA).free < RESERVE:
            log("disk reserve, not recording")
            time.sleep(30)
            continue
        total, quota = enforce_quota(cfg)
        if total >= quota:
            log("quota full", total, quota)
            time.sleep(30)
            continue
        if not record_segment(cfg):
            time.sleep(3)


if __name__ == "__main__":
    main()
