#!/usr/bin/env python3
"""Galerie vidéo partagée par le portail public et l'administration.

Une seule source pour les cartes, leur style et leur lecteur : les deux
galeries ne peuvent plus dériver. L'administration ajoute seulement la
suppression et la purge des sous-titres IA. Le lecteur garde les contrôles natifs du navigateur, PiP et
Cast compris ; l'envoi par la carte reste un repli.
"""
import html
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse


# Nom d'une capture : instant, modèle, sujet, puis identifiant
# hexadécimal court. Les routes portail et admin partagent cette
# règle, sinon elles rejettent les captures réellement produites.
CAPTURE_FILENAME_RE = re.compile(
    r"\d+\.\d+s-[a-z0-9-]+-[a-z0-9]+\.jpg")


def is_capture_filename(filename):
    return bool(CAPTURE_FILENAME_RE.fullmatch(str(filename or "")))


CSS = (
    ".dv-gallery-grid{display:grid;grid-template-columns:"
    "repeat(auto-fill,minmax(min(100%,17rem),1fr));gap:1rem;"
    "list-style:none;padding:0;margin:1rem 0}"
    ".dv-gallery-card{background:#121c26;border:1px solid #22344a;"
    "border-radius:.8rem;overflow:hidden;"
    "box-shadow:0 10px 28px rgba(0,0,0,.32)}"
    ".dv-gallery-player{position:relative;background:#000}"
    ".dv-gallery-card video{display:block;width:100%;"
    "aspect-ratio:16/9;object-fit:cover;background:#000}"
    ".dv-capture-popups{position:absolute;top:.6rem;right:.6rem;"
    "display:flex;flex-direction:column;gap:.5rem;align-items:flex-end;"
    "pointer-events:none;z-index:3;max-width:min(46%,15rem)}"
    ".dv-capture-popup{margin:0;background:rgba(8,14,20,.88);"
    "border:1px solid rgba(255,255,255,.35);border-radius:.7rem;"
    "overflow:hidden;box-shadow:0 10px 28px rgba(0,0,0,.45);"
    "opacity:0;transform:translateY(-.4rem) scale(.96);"
    "transition:opacity .25s ease,transform .25s ease}"
    ".dv-capture-popup.dv-show{opacity:1;transform:none}"
    ".dv-capture-popup img{display:block;width:100%;height:auto;"
    "max-height:9rem;object-fit:cover}"
    ".dv-capture-popup figcaption{padding:.3rem .55rem;"
    "font-size:.82rem;font-weight:700;color:#fff;white-space:nowrap;"
    "overflow:hidden;text-overflow:ellipsis}"
    "@media (prefers-reduced-motion:reduce){"
    ".dv-capture-popup{transition:none}}"
    ".dv-gallery-meta{padding:.8rem .9rem 1rem}"
    ".dv-gallery-meta b{display:block;overflow-wrap:anywhere;"
    "line-height:1.35}"
    ".dv-gallery-meta span{display:block;color:#9fb6c9;"
    "font-size:.92rem;margin:.3rem 0 .7rem}"
    ".dv-post-progress{margin:.2rem 0 .8rem;color:#c9d6e2;"
    "font-size:.9rem}"
    ".dv-post-progress progress{display:block;width:100%;"
    "height:.55rem;margin-top:.35rem;accent-color:#22c55e}"
    ".dv-model3d-toggle{margin:-.35rem 0 .8rem;color:#c9d6e2;"
    "font-size:.92rem}"
    ".dv-model3d-toggle label{display:inline-flex;gap:.5rem;"
    "align-items:center;min-height:2.75rem;cursor:pointer}"
    ".dv-model3d-toggle input{width:1.25rem;height:1.25rem;"
    "accent-color:#22c55e}"
    ".dv-gallery-actions{display:flex;gap:.5rem;flex-wrap:wrap;"
    "align-items:center}"
    ".dv-gallery-actions a,.dv-gallery-actions button{"
    "display:inline-flex;align-items:center;justify-content:center;"
    "min-height:2.75rem;padding:.55rem .95rem;border-radius:999px;"
    "font:inherit;font-weight:700;text-decoration:none;margin:0}"
    ".dv-gallery-actions a{background:#1f8fff;color:#fff}"
    ".dv-gallery-actions .cast-gallery{background:#1f8fff;color:#fff;"
    "border:0;cursor:pointer}"
    ".dv-gallery-actions .gallery-delete{background:transparent;"
    "color:#fca5a5;border:1px solid #7f2d2d;cursor:pointer}"
    ".dv-gallery-actions .gallery-delete-ai{background:transparent;"
    "color:#fcd34d;border:1px solid #92600a;cursor:pointer;"
    "width:2.75rem;padding:.35rem}"
    ".dv-gallery-actions .gallery-delete-ai svg{width:1.65rem;"
    "height:1.65rem;display:block}"
    ".dv-gallery-actions .gallery-delete-model3d{"
    "background:transparent;color:#86efac;"
    "border:1px solid #166534;cursor:pointer;"
    "width:2.75rem;padding:.35rem}"
    ".dv-gallery-actions .gallery-delete-model3d svg{"
    "width:1.65rem;height:1.65rem;display:block}"
    ".dv-gallery-actions .model3d-link{background:#14532d}"
    ".dv-gallery-actions .cast-state{display:block;flex-basis:100%;"
    "margin-top:.5rem;color:#9fb6c9}"
    ".dv-gallery-actions .cast-choice{margin:.3rem .3rem 0 0;"
    "padding:.5rem .8rem;border:1px solid #2c4258;"
    "background:#1c2a38;color:#eef4f9;cursor:pointer}"
    ".dv-gallery-empty{background:#0b0f14;border:1px dashed #2c4258;"
    "border-radius:.8rem;padding:.8rem .9rem;color:#c9d6e2}"
)


SCRIPT = """<script>
(function(){
  // Administration directe sur son port : l'API Cast vit sur le
  // portail, meme nom d'hote sans port. Via le portail ou en
  // public, meme origine.
  var castBase = location.pathname.indexOf('/admin') === 0 ||
      !location.port || location.port === '80' ||
      location.port === '443'
    ? '' : location.protocol + '//' + location.hostname;

  // Cast natif du lecteur : Chrome n'affiche son bouton que s'il
  // connait une route distante pour cette source. L'ecoute de
  // disponibilite ne demarre pas toute seule : sans cet appel a
  // watchAvailability, le menu du lecteur reste sans Cast, meme
  // avec une TV sur le reseau. On l'arme donc pour chaque video,
  // des la source posee et quand les metadonnees arrivent.
  function watchRemote(v){
    if (!v || v.dataset.remoteWatch || !v.remote ||
        !v.remote.watchAvailability) return;
    v.dataset.remoteWatch = "1";
    try {
      var watching = v.remote.watchAvailability(function(){});
      if (watching && watching.catch)
        watching.catch(function(){
          delete v.dataset.remoteWatch;
        });
    } catch (e) {
      delete v.dataset.remoteWatch;
    }
  }

  document.querySelectorAll("video[data-hls]").forEach(function(v){
    // HLS VOD des que le navigateur le lit nativement, Chrome
    // Android compris. Le MP4 fragmente brut obligeait le
    // navigateur a parcourir les fragments pour trouver duree
    // et premiere image : apercu lent. La playlist donne duree
    // et segments d'environ une seconde, donc l'apercu demarre
    // sur le premier segment. Sans HLS natif, repli MP4.
    // HLS natif seulement en contexte securise : en HTTP simple,
    // Chrome Android annonce parfois HLS mais ne montre aucun
    // apercu. Le MP4 par plages et le poster prennent le relais.
    if (window.isSecureContext &&
        v.canPlayType("application/vnd.apple.mpegurl"))
      v.src = v.dataset.hls;
    watchRemote(v);
    v.addEventListener("loadedmetadata", function(){
      watchRemote(v);
    });
  });


  // Captures de post-production : popup ephemere au moment ou le
  // sujet a ete detecte, pendant la lecture en galerie. La capture
  // ne bloque ni les controles ni les sous-titres, elle disparait
  // seule apres quelques secondes. Un retour en arriere la rejoue.
  var mediaBase = location.pathname.indexOf('/admin') === 0
    ? '/admin/media' : '/media';
  function captureLabel(capture){
    var total = Math.max(0, Math.round(capture.t));
    var clock = Math.floor(total / 60) + ':' +
      ('0' + (total % 60)).slice(-2);
    return capture.label + ' · ' + clock;
  }
  document.querySelectorAll("video[data-captures]").forEach(function(v){
    var captures = [];
    try { captures = JSON.parse(v.dataset.captures || "[]"); }
    catch (e) { captures = []; }
    if (!captures.length) return;
    var box = v.parentElement.querySelector(".dv-capture-popups");
    if (!box) return;
    var shown = {};
    var lastTime = 0;
    function show(capture){
      var key = capture.src;
      if (shown[key]) return;
      shown[key] = true;
      while (box.children.length >= 3)
        box.removeChild(box.firstChild);
      var figure = document.createElement("figure");
      figure.className = "dv-capture-popup";
      var img = document.createElement("img");
      img.onerror = function(){
        if (figure.parentElement === box)
          box.removeChild(figure);
      };
      img.src = mediaBase + "/capture/" + capture.src;
      img.alt = captureLabel(capture);
      var caption = document.createElement("figcaption");
      caption.textContent = captureLabel(capture);
      figure.appendChild(img);
      figure.appendChild(caption);
      box.appendChild(figure);
      requestAnimationFrame(function(){
        figure.classList.add("dv-show");
      });
      setTimeout(function(){
        figure.classList.remove("dv-show");
        setTimeout(function(){
          if (figure.parentElement === box)
            box.removeChild(figure);
        }, 300);
      }, 3500);
    }
    function check(){
      var now = v.currentTime || 0;
      if (now < lastTime - 1) {
        captures.forEach(function(capture){
          if (capture.t > now) delete shown[capture.src];
        });
      }
      captures.forEach(function(capture){
        if (now >= capture.t && now <= capture.t + 2.5)
          show(capture);
      });
      lastTime = now;
    }
    v.addEventListener("timeupdate", check);
    v.addEventListener("seeked", check);
    v.addEventListener("play", function(){
      // Precharge seulement les captures proches, pour ne pas
      // charger toute la galerie a l'ouverture de la page.
      captures.forEach(function(capture){
        if (capture.t >= v.currentTime &&
            capture.t <= v.currentTime + 45) {
          var preload = new Image();
          preload.src = mediaBase + "/capture/" + capture.src;
        }
      });
      check();
    });
  });

  // Repli : envoi par la carte, si le recepteur ne sait pas
  // ouvrir l'adresse du navigateur (administration authentifiee,
  // HTTPS auto-signe).
  async function send(name, device, state){
    state.textContent = "Envoi vers " + device.name + "…";
    var resp = await fetch(castBase + "/api/cast/send", {
      method:"POST",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({id:device.id, name:name})});
    var data = await resp.json().catch(function(){return {};});
    if (!resp.ok)
      throw new Error(data.error || "Envoi impossible.");
    state.textContent = "Vidéo sur " + data.name + ".";
  }
  document.querySelectorAll(".cast-gallery").forEach(function(btn){
    btn.addEventListener("click", async function(){
      var state = btn.parentElement.querySelector(".cast-state");
      btn.disabled = true;
      try {
        state.textContent = "Recherche d'un écran…";
        var resp = await fetch(
          castBase + "/api/cast/devices?refresh=1");
        var data = await resp.json().catch(function(){return {};});
        var devices = data.devices || [];
        if (!devices.length)
          throw new Error(
            "Aucune TV trouvée sur le réseau maison.");
        if (devices.length === 1) {
          await send(btn.dataset.name, devices[0], state);
        } else {
          state.textContent = "Choisissez l'écran : ";
          devices.forEach(function(device){
            var choice = document.createElement("button");
            choice.type = "button";
            choice.className = "cast-choice";
            choice.textContent = device.name;
            choice.addEventListener("click", async function(){
              try {
                await send(btn.dataset.name, device, state);
              } catch(e) { state.textContent = e.message; }
            });
            state.appendChild(choice);
          });
        }
      } catch(e) { state.textContent = e.message; }
      btn.disabled = false;
    });
  });
})();
</script>"""


def entries(media_dir):
    """Segments fermés de la galerie, plus récents d'abord."""
    try:
        names = sorted(os.listdir(media_dir), reverse=True)
    except OSError:
        return []
    found = []
    for name in names:
        if not name.endswith(".mp4") or name.endswith(".part.mp4"):
            continue
        try:
            found.append(
                (name, os.stat(os.path.join(media_dir, name))))
        except OSError:
            continue
    return found



CAPTURE_MODELS = (
    "picodet-xs-320", "picodet-s-320", "picodet-xs-416",
    "picodet-s-416", "places365-resnet18")


_poster_lock = threading.Lock()


def poster_file(media_dir, name):
    """Apercu JPEG d'une video, genere une fois puis en cache.

    L'attribut poster s'affiche en HTTP comme en HTTPS, sans
    attendre que le navigateur decode la premiere image du MP4
    fragmente ou de la playlist HLS. Generation paresseuse a la
    premiere demande, verrouillee, image a une seconde.
    """
    name = os.path.basename(name)
    if not name.endswith(".mp4") or name.endswith(".part.mp4"):
        return None
    video = os.path.join(media_dir, name)
    if not os.path.isfile(video):
        return None
    poster = os.path.join(media_dir, ".poster-" + name[:-4] + ".jpg")
    try:
        if os.path.getsize(poster) > 0 and \
                os.path.getmtime(poster) >= os.path.getmtime(video):
            return poster
    except OSError:
        pass
    with _poster_lock:
        try:
            if os.path.getsize(poster) > 0 and \
                    os.path.getmtime(poster) >= os.path.getmtime(video):
                return poster
        except OSError:
            pass
        tmp = poster + ".tmp.jpg"
        for seek in ("1", "0"):
            try:
                result = subprocess.run(
                    ["ffmpeg", "-nostdin", "-v", "error",
                     "-threads", "1", "-filter_threads", "1",
                     "-ss", seek, "-i", video, "-frames:v", "1",
                     "-vf", "scale=min(iw\\,640):-2", "-q:v", "4",
                     "-y", tmp],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=30)
            except Exception:
                return None
            try:
                if result.returncode == 0 and os.path.getsize(tmp) > 0:
                    os.replace(tmp, poster)
                    return poster
            except OSError:
                pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return None


def captures_for(media_dir, name):
    """Captures de post-production d'une vidéo, par instant.

    Elles vivent dans le répertoire du même nom que le fichier
    sous-titres, sans extension, et leur nom commence par
    l'instant dans la vidéo en secondes.
    """
    stem = name[:-4]
    directory = os.path.join(media_dir, stem)
    # Manifeste de la selection globale : libelles exacts.
    try:
        with open(os.path.join(directory, "manifest.json"),
                  encoding="utf-8") as f:
            manifest = json.load(f)
        captures = []
        for item in manifest.get("captures", []):
            filename = os.path.basename(item.get("file", ""))
            if filename and os.path.isfile(
                    os.path.join(directory, filename)):
                captures.append({
                    "t": float(item["t"]),
                    "src": urllib.parse.quote(stem) + "/" +
                           urllib.parse.quote(filename),
                    "label": item.get("label") or "sujet détecté"})
        if captures:
            return sorted(captures,
                          key=lambda item: (item["t"], item["src"]))
    except Exception:
        pass
    try:
        files = sorted(os.listdir(directory))
    except OSError:
        return []
    captures = []
    for filename in files:
        match = re.match(
            r"^(\d+\.\d+)s-(.+)-([a-z0-9]+)\.jpg$", filename)
        if not match:
            continue
        slug = match.group(2)
        for model_id in CAPTURE_MODELS:
            if slug.startswith(model_id + "-"):
                slug = slug[len(model_id) + 1:]
                break
        label = slug.replace("-", " ").strip() or "sujet détecté"
        captures.append({
            "t": float(match.group(1)),
            "src": urllib.parse.quote(stem) + "/" +
                   urllib.parse.quote(filename),
            "label": label,
        })
    return sorted(captures, key=lambda item: (item["t"], item["src"]))


def cards_html(media_dir, admin=False, progress=None):
    """Cartes galerie, identiques en public et en administration.

    Même lecteur, même première image, même démarrage progressif.
    L'administration ajoute seulement la suppression et, quand
    l'état est fourni, la complétude de la post-production de
    chaque vidéo et sa case modèle 3D : cochée par défaut,
    décochée elle désactive le calcul pour cette seule vidéo.
    """
    rows = ""
    for name, st in entries(media_dir):
        quoted = urllib.parse.quote(name)
        date = time.strftime(
            "%d/%m/%Y %H:%M", time.localtime(st.st_mtime))
        vtt = name[:-4] + ".vtt"
        has_vtt = os.path.isfile(os.path.join(media_dir, vtt))
        track = (
            "<track kind='subtitles' srclang='fr' "
            "label='Français' default "
            "src='/media/file/%s'>" % urllib.parse.quote(vtt)
            if has_vtt else "")
        subtitle_link = (
            "<a href='/media/download/%s'>Sous-titres (.vtt)</a>"
            % urllib.parse.quote(vtt) if has_vtt else "")
        progress_html = ""
        if admin and progress is not None:
            item = progress.get(name) or {}
            percent = max(0, min(100, int(item.get("percent", 0))))
            label = item.get("label") or (
                "Post-production des sous-titres : en attente")
            progress_html = (
                "<div class='dv-post-progress'>%s"
                "<progress max='100' value='%d' "
                "aria-label='%s'></progress></div>"
                % (html.escape(label), percent,
                   html.escape(label, quote=True)))
            model = item.get("model3d") or {}
            if model:
                m_percent = max(
                    0, min(100, int(model.get("percent", 0))))
                m_label = model.get("label") or "Modèle 3D"
                progress_html += (
                    "<div class='dv-post-progress'>%s"
                    "<progress max='100' value='%d' "
                    "aria-label='%s'></progress></div>"
                    % (html.escape(m_label), m_percent,
                       html.escape(m_label, quote=True)))
                # Case par vidéo, enregistrée dès le changement :
                # décocher désactive le calcul 3D de cette seule
                # vidéo, sans supprimer modèle ni chantier.
                progress_html += (
                    "<form class='dv-model3d-toggle' method='post' "
                    "action='/media/model3d-enabled'>"
                    "<input type='hidden' name='name' value='%s'>"
                    "<input type='hidden' name='_sub' "
                    "value='galerie'>"
                    "<label><input type='checkbox' name='enabled' "
                    "value='1'%s "
                    "onchange='this.form.submit()'>"
                    "Calculer le modèle 3D pour cette vidéo"
                    "</label></form>"
                    % (html.escape(name, quote=True),
                       "" if model.get("disabled") else " checked"))
        delete = ""
        delete_ai = ""
        delete_model3d = ""
        if admin:
            model_state = {}
            if progress is not None:
                model_state = (progress.get(name) or {}).get(
                    "model3d") or {}
            if model_state.get("status") in (
                    "ready", "validated", "failed", "blocked"):
                # Cube en fil de fer, points intérieurs, barré :
                # suppression du modèle 3D en vue d'un recalcul,
                # comme dans le menu de la restitution.
                delete_model3d_icon = (
                    "<svg viewBox='0 0 64 64' aria-hidden='true' "
                    "fill='none' stroke='currentColor' "
                    "stroke-width='3.4' stroke-linecap='round' "
                    "stroke-linejoin='round'>"
                    "<path d='M32 6l22 12v28L32 58 10 46V18z'/>"
                    "<path d='M10 18l22 12 22-12M32 30v28'/>"
                    "<path d='M21 24v16M43 24v16M21 40l22-12' "
                    "stroke-dasharray='0.1 5.5'/>"
                    "<path d='M10 56L56 8' stroke='#f87171' "
                    "stroke-width='4.5'/></svg>")
                delete_model3d = ((
                    "<form method='post' "
                    "action='/media/model3d-action' "
                    "onsubmit=\"return confirm("
                    "'Supprimer ce modèle 3D et le recalculer "
                    "en post-production ?')\">"
                    "<input type='hidden' name='name' value='%s'>"
                    "<input type='hidden' name='_sub' "
                    "value='galerie'>"
                    "<button class='gallery-delete-model3d' "
                    "name='action' value='delete' "
                    "aria-label='Supprimer le modèle 3D et le "
                    "recalculer' "
                    "title='Supprimer le modèle 3D et le "
                    "recalculer'>"
                    + delete_model3d_icon + "</button></form>")
                    % html.escape(name, quote=True))
            # Icône fusion des deux images fournies : bulle de
            # sous-titres et cerveau-circuit, barrés.
            delete_ai_icon = (
                "<svg viewBox='0 0 64 64' aria-hidden='true' "
                "fill='none' stroke='currentColor' "
                "stroke-width='3.4' stroke-linecap='round' "
                "stroke-linejoin='round'>"
                "<path d='M8 10h34v26H24L12 48V36H8z'/>"
                "<path d='M15 18h15M36 18h-3M15 26h6M27 26h9'/>"
                "<path d='M43 22c7-5 15 1 13 9-1 6-7 8-12 6'/>"
                "<path d='M47 27h.1M52 34h.1M45 38c4 4 10 3 12-2'/>"
                "<path d='M10 56L56 8' stroke='#f87171' "
                "stroke-width='4.5'/></svg>")
            delete_ai = ((
                "<form method='post' action='/media/delete-ai' "
                "onsubmit=\"return confirm("
                "'Supprimer les sous-titres et captures générés "
                "par les modèles IA locaux, et relancer la "
                "post-production de cette vidéo ?')\">"
                "<input type='hidden' name='name' value='%s'>"
                "<input type='hidden' name='_sub' value='galerie'>"
                "<button class='gallery-delete-ai' "
                "aria-label='Supprimer les sous-titres IA' "
                "title='Supprimer les sous-titres IA'>"
                + delete_ai_icon + "</button></form>")
                % html.escape(name, quote=True))
            delete = (
                "<form method='post' action='/media/delete' "
                "onsubmit=\"return confirm("
                "'Supprimer cette vidéo ?')\">"
                "<input type='hidden' name='name' value='%s'>"
                "<input type='hidden' name='_sub' value='galerie'>"
                "<button class='gallery-delete'>"
                "Supprimer</button></form>"
                % html.escape(name, quote=True))
        model_link = ""
        if admin and progress is not None:
            model = (progress.get(name) or {}).get("model3d") or {}
            if model.get("status") in ("ready", "validated",
                                       "running", "failed",
                                       "blocked", "invalidated"):
                model_link = (
                    "<a class='model3d-link' "
                    "href='/media/model3d/%s'>Modèle 3D</a>"
                    % quoted)
        captures = captures_for(media_dir, name)
        captures_attr = (
            " data-captures='%s'" % html.escape(
                json.dumps(captures, ensure_ascii=False), quote=True)
            if captures else "")
        rows += (
            "<li class='dv-gallery-card'>"
            "<div class='dv-gallery-player'>"
            "<video controls preload='metadata' playsinline "
            "poster='/media/poster/%s.jpg' "
            "data-hls='/media/hls/%s.m3u8'%s "
            "src='/media/file/%s'>%s</video>"
            "<div class='dv-capture-popups' aria-live='polite'></div>"
            "</div>"
            "<div class='dv-gallery-meta'><b>%s</b>"
            "<span>%s · %.1f Mio</span>%s"
            "<div class='dv-gallery-actions'>"
            "<a href='/media/download/%s'>Télécharger</a>"
            "<button type='button' class='cast-gallery' "
            "data-name='%s'>Envoyer à la TV</button>"
            "%s%s"
            "<span class='cast-state' aria-live='polite'></span>"
            "</div></div></li>"
            % (quoted, quoted, captures_attr, quoted, track,
               html.escape(name), date,
               st.st_size / 1048576, progress_html, quoted,
               html.escape(name, quote=True), subtitle_link,
               model_link + delete_model3d + delete_ai
               + delete))
    if not rows:
        return ("<p class='dv-gallery-empty'>Aucune vidéo "
                "enregistrée pour le moment.</p>" + SCRIPT)
    return ("<ul class='dv-gallery-grid'>" + rows + "</ul>"
            + SCRIPT)
