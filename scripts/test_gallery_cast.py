#!/usr/bin/env python3
"""Galerie : HLS VOD fMP4, lecture par tranches, Cast FMP4."""
import os
import struct
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "roles", "app", "files"))
import gallery  # noqa: E402
import media_hls  # noqa: E402
import portal  # noqa: E402


def box(typ, payload):
    return struct.pack(">I", len(payload) + 8) + typ + payload


def fullbox(typ, flags, payload):
    return box(typ, b"\0" + flags.to_bytes(3, "big") + payload)


def fragmented_mp4(path):
    tkhd = fullbox(b"tkhd", 0, struct.pack(">II", 0, 0)
                   + struct.pack(">I", 1) + b"\0" * 52)
    mdhd = fullbox(b"mdhd", 0, struct.pack(">IIII", 0, 0, 90000, 0)
                   + b"\0" * 4)
    hdlr = fullbox(b"hdlr", 0, struct.pack(">I", 0) + b"vide"
                   + b"\0" * 12)
    trak = box(b"trak", tkhd + box(b"mdia", mdhd + hdlr))
    trex = fullbox(b"trex", 0,
                   struct.pack(">IIIII", 1, 1, 3000, 0, 0x00010000))
    moov = box(b"moov", trak + box(b"mvex", trex))
    data = box(b"ftyp", b"isom" + struct.pack(">I", 0) + b"isomiso6")
    data += moov
    # 10 fragments d'1/30 s... duree trex 3000/90000 : il en faut
    # 150 pour depasser 4 s ; image cle tous les 30 fragments.
    for i in range(150):
        keyframe = i % 30 == 0
        flags = 0x020000 | 0x000020
        tfhd = fullbox(b"tfhd", flags, struct.pack(">II", 1, 0 if keyframe else 0x00010000))
        tfdt = fullbox(b"tfdt", 0, struct.pack(">I", i * 3000))
        trun = fullbox(b"trun", 0, struct.pack(">I", 1))
        moof = box(b"moof", box(b"traf", tfhd + tfdt + trun))
        data += moof + box(b"mdat", b"x" * 100)
    with open(path, "wb") as f:
        f.write(data)
    return len(data)


def test_playlist():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "drone-test.mp4")
        size = fragmented_mp4(path)
        found = media_hls.segments(path)
        assert found and found[0][0] == 0 and found[0][1] > 0
        assert len(found) >= 3, found
        total = sum(item[2] for item in found[1:])
        assert 4.9 < total < 5.1, total
        # Les plages couvrent tout le fichier sans trou.
        cursor = found[0][1]
        for start, length, _seconds in found[1:]:
            assert start == cursor, (start, cursor)
            cursor += length
        assert cursor == size
        text = media_hls.playlist(path, "/media/file?name=x.mp4")
        assert "#EXT-X-MAP:" in text and "BYTERANGE=" in text
        assert "#EXT-X-PLAYLIST-TYPE:VOD" in text
        assert text.rstrip().endswith("#EXT-X-ENDLIST")
        # MP4 classique : pas de playlist, repli progressif.
        classic = os.path.join(tmp, "classic.mp4")
        with open(classic, "wb") as f:
            f.write(box(b"ftyp", b"isom" + b"\0" * 8)
                    + box(b"moov", b"") + box(b"mdat", b"x" * 10))
        assert media_hls.playlist(classic, "/x") is None


def test_cap_range():
    size = 76 * 1024 * 1024
    assert portal.cap_range((0, size - 1, 200), size) == \
        (0, portal.MEDIA_CHUNK - 1, 206)
    assert portal.cap_range((0, size - 1, 206), size)[1] == \
        portal.MEDIA_CHUNK - 1
    assert portal.cap_range((size - 100, size - 1, 206), size) == \
        (size - 100, size - 1, 206)
    # Plage explicite honoree : segments HLS de l'apercu.
    assert portal.cap_range(
        (0, 3 * 1024 * 1024, 206), size, explicit=True) == \
        (0, 3 * 1024 * 1024, 206)
    assert portal.cap_range(None, size) is None


def test_cast_load_announces_fmp4():
    source = open(os.path.join(
        ROOT, "roles", "app", "files", "portal.py")).read()
    assert '"hlsSegmentFormat": "FMP4"' in source
    assert '"hlsVideoSegmentFormat": "FMP4"' in source
    assert 'stream_type="BUFFERED"' in source
    # Bouton Cast natif du lecteur : PiP conserve, et surtout
    # Chrome ne decouvre la route distante que si la page arme
    # watchAvailability pour chaque lecteur.
    assert "disableRemotePlayback" not in source
    assert "disablePictureInPicture" not in source
    assert "watchAvailability" in gallery.SCRIPT
    assert "loadedmetadata" in gallery.SCRIPT
    # HLS VOD des que le navigateur le lit, Chrome Android
    # compris : le MP4 fragmente brut faisait scanner tout le
    # fichier avant la premiere image de l'apercu.
    assert "iPhone|iPad|iPod" not in gallery.SCRIPT
    assert 'canPlayType("application/vnd.apple.mpegurl")' in \
        gallery.SCRIPT
    assert "data-hls='/media/hls/%s.m3u8'" in open(os.path.join(
        ROOT, "roles", "app", "files", "gallery.py")).read()
    admin_source = open(os.path.join(
        ROOT, "roles", "app", "files", "admin.py")).read()
    # Une seule galerie partagee : public et admin ne derivent plus.
    assert "gallery.cards_html(self.MEDIA_DIR)" in source
    assert "progress=_gallery_postproduction_progress()" in admin_source
    # Un echec 3D isole ne doit pas effacer l'etat sous-titres.
    assert "Chaque calcul est isolé" in admin_source
    assert admin_source.count("except Exception:") >= 3
    assert "preload='none'" not in admin_source
    assert "IntersectionObserver" not in gallery.SCRIPT
    assert "disableRemotePlayback" not in admin_source
    assert "disablePictureInPicture" not in admin_source
    index = open(os.path.join(
        ROOT, "roles", "app", "files", "portal", "index.html")).read()
    # Les boutons Envoyer crees pendant la recherche sont reactives
    # quand elle se termine, sinon ils restent grises.
    assert "function setCastBusy(busy)" in index
    assert "btn.disabled = busy" in index
    assert "finally { setCastBusy(false); }" in index


def test_cast_video_capable():
    # ca : bit 0 video, bit 2 audio. Enceinte seule exclue,
    # TV et Chromecast gardes, inconnu garde par prudence.
    assert portal._cast_video_capable({"ca": "5"})
    assert portal._cast_video_capable({"ca": "4101"})
    assert not portal._cast_video_capable({"ca": "4"})
    assert not portal._cast_video_capable({"ca": "199428"})
    assert portal._cast_video_capable({})
    assert portal._cast_video_capable({"ca": "illisible"})



def test_capture_popups():
    with tempfile.TemporaryDirectory() as tmp:
        fragmented_mp4(os.path.join(tmp, "vol.mp4"))
        os.makedirs(os.path.join(tmp, "vol"))
        for name in ("000012.000s-picodet-s-320-une-personne-9960836e83.jpg",
                     "000004.500s-places365-resnet18-une-maison-a4e4b92ab1.jpg",
                     "autre.jpg"):
            with open(os.path.join(tmp, "vol", name), "wb") as f:
                f.write(b"jpeg")
        captures = gallery.captures_for(tmp, "vol.mp4")
        assert [item["t"] for item in captures] == [4.5, 12.0]
        assert [item["label"] for item in captures] == [
            "une maison", "une personne"]
        public = gallery.cards_html(tmp)
        admin = gallery.cards_html(tmp, admin=True)
        for page in (public, admin):
            assert "data-captures=" in page
            assert "dv-capture-popups" in page
            assert "une personne" in page
        # Popup ephemere au moment de la capture, rejoue apres
        # retour en arriere, sans bloquer les controles.
        assert "capture.t + 2.5" in gallery.SCRIPT
        assert "3500" in gallery.SCRIPT
        assert "pointer-events:none" in gallery.CSS
        assert "/capture/" in gallery.SCRIPT
        source = open(os.path.join(
            ROOT, "roles", "app", "files", "portal.py")).read()
        admin_source = open(os.path.join(
            ROOT, "roles", "app", "files", "admin.py")).read()
        assert 'path.startswith("/media/capture/")' in source
        assert 'path.startswith("/media/capture/")' in admin_source
        # Suffixe hash hexadécimal accepté par les deux routes,
        # via la règle partagée ; traversée toujours refusée.
        assert gallery.is_capture_filename(
            "000004.000s-picodet-s-416-une-voiture-9960836e83.jpg")
        assert not gallery.is_capture_filename("../secret.jpg")
        assert "gallery.is_capture_filename(filename)" in source
        assert "gallery.is_capture_filename(filename)" in admin_source
        assert "img.onerror" in gallery.SCRIPT
        # Apercu en HTTP comme en HTTPS : poster JPEG en cache,
        # HLS natif reserve au contexte securise.
        assert "poster='/media/poster/vol.mp4.jpg'" in public
        assert "window.isSecureContext" in gallery.SCRIPT
        assert 'path.startswith("/media/poster/")' in source
        assert 'path.startswith("/media/poster/")' in admin_source

if __name__ == "__main__":
    test_playlist()
    test_cap_range()
    test_cast_load_announces_fmp4()
    test_cast_video_capable()
    test_capture_popups()
    print("test_gallery_cast: OK")
