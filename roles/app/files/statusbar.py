#!/usr/bin/env python3
"""Barre de statut sobre, partagee portail et administration.

Collecte volontairement pauvre : /proc, /sys, compteurs HCI du
noyau et etat volatile deja publie par le gestionnaire. Les
SSID Wi-Fi ne sortent que dans le detail deplie, pour dire a
quel reseau la carte est cliente et quel point d'acces elle
emet selon le mode ; aucune adresse ni aucun nom Bluetooth
ne sortent : si un
appareil est lie, seul son RSSI agrege est lu, sans scan. Le
resultat est mis en cache et partage par tous les navigateurs ; le temps reel est
borne a deux secondes et reste deconseille dans l'administration.
Sans jauge materielle, la batterie est estimee depuis la charge
de depart declaree par l'operateur, avec la calibration mesuree
sur batteries reelles : decharge %/h = (2500 / capacite mAh) x
(6,0 + 6,0 x charge 1 min). L'integration est greffee sur
l'echantillon analytics deja pris chaque minute au repos, donc
aucun processus, aucun sondage et aucun reveil supplementaires ;
l'etat vit en memoire volatile, jamais sur la carte SD.
"""
import fcntl
import json
import os
import re
import socket
import struct
import subprocess
import threading
import time

import dvconfig

CONF = dvconfig.CONF
REFRESH_CHOICES = (30, 60, 2)  # 2 = temps reel borne, deconseille
DISPLAY_CHOICES = ("persistent", "auto")
_lock = threading.Lock()
_cache = {"ts": 0.0, "ttl": 0.0, "data": None, "cpu": None,
          "bluetooth": None, "bluetooth_rssi": None}

CSS = """
body.dv-statusbar-on{padding-top:calc(2.45rem + env(safe-area-inset-top))}
body.dv-statusbar-on #coin{top:calc(2.5rem + env(safe-area-inset-top))}
.dv-statusbar{position:fixed;top:0;left:0;right:0;z-index:60;
box-sizing:border-box;width:100%;display:flex;align-items:center;
gap:.45rem;min-height:calc(1.85rem + env(safe-area-inset-top));
padding:calc(.24rem + env(safe-area-inset-top))
 max(.55rem,env(safe-area-inset-right)) .18rem
 max(.55rem,env(safe-area-inset-left));border-radius:0;border:0;
border-bottom:1px solid rgba(255,255,255,.24);
background:rgba(8,12,17,.88);color:#dbe7f2;
font:600 .8rem/1.15 system-ui,-apple-system,sans-serif;
white-space:nowrap;transition:opacity .35s,transform .35s}
.dv-statusbar[hidden]{display:none!important}
.dv-statusbar.dv-status-hidden{opacity:0;pointer-events:none;
transform:translateY(-100%)}
.dv-status-side{display:flex;align-items:center;gap:.42rem;min-width:0}
.dv-status-left{margin-right:auto}.dv-status-right{margin-left:auto}
.dv-status-item{display:inline-flex;align-items:center;gap:.2rem}
.dv-bt-icon{width:.82em;height:1.05em;display:block;flex:none}
.dv-cpu-icon,.dv-ram-icon,.dv-load-icon,.dv-disk-icon{width:1.08rem;height:1.08rem;display:block;flex:none}
.dv-status-tile .dv-cpu-icon,.dv-status-tile .dv-ram-icon,.dv-status-tile .dv-load-icon,.dv-status-tile .dv-disk-icon{width:1.75rem;height:1.75rem}
.dv-status-tile .dv-bt-icon{width:1.15rem;height:1.5rem}
.dv-wifi-icon{width:1.15rem;height:1.15rem;display:block;flex:none}
.dv-status-ssid{max-width:7rem;overflow:hidden;text-overflow:ellipsis}
.dv-status-ssid[hidden]{display:none!important}
.dv-battery-icon{width:1.45rem;height:.85rem;display:block;flex:none}
.dv-status-tile .dv-wifi-icon{width:1.8rem;height:1.8rem}
.dv-status-tile .dv-battery-icon{width:2.2rem;height:1.3rem}
.dv-status-icon{font-size:.95rem;line-height:1}
.dv-status-onair{color:#8fa3b5;letter-spacing:.06em;font-weight:800}
.dv-status-onair.on{color:#fff}
.dv-status-onair .dv-status-dot{width:.5rem;height:.5rem;border-radius:50%;
background:#5b6b7a;display:inline-block}
.dv-status-onair.on .dv-status-dot{background:#ef4444;
box-shadow:0 0 0 .18rem rgba(239,68,68,.22)}
.dv-status-dim{opacity:.48}
.dv-ok{color:#4ade80}.dv-warn{color:#fbbf24}.dv-bad{color:#f87171}
.dv-status-item[hidden],.dv-status-tile[hidden]{display:none!important}

.dv-statusbar{touch-action:pan-x;cursor:pointer}
.dv-statusbar button{min-height:0;margin:0}
.dv-status-toggle{margin-left:.1rem;padding:.05rem .3rem;border:0;
background:none;color:inherit;font:inherit;font-size:.8rem;cursor:pointer}
.dv-status-toggle:focus-visible{outline:2px solid #7db8ff;outline-offset:1px}
.dv-status-panel{position:fixed;top:calc(1.85rem + env(safe-area-inset-top));
left:0;right:0;z-index:59;box-sizing:border-box;width:100%;
background:rgba(8,12,17,.96);color:#dbe7f2;border-radius:0;
border-bottom:1px solid rgba(255,255,255,.24);
padding:.7rem max(.7rem,env(safe-area-inset-right)) .8rem
 max(.7rem,env(safe-area-inset-left));
font:600 .95rem/1.3 system-ui,-apple-system,sans-serif;
touch-action:pan-x;transition:transform .3s,opacity .3s}
.dv-status-panel[hidden]{display:none!important}
.dv-status-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(8.5rem,1fr));
gap:.55rem;max-width:56rem;margin:0 auto}
.dv-status-tile{display:flex;align-items:center;gap:.6rem;
background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.14);
border-radius:.7rem;padding:.55rem .7rem;min-height:3.4rem}
.dv-status-tile .dv-status-icon{font-size:1.7rem}
.dv-status-tile b{display:block;font-size:.92rem}
.dv-status-tile span span{display:block;color:#a9bfd2;font-size:.85rem;
font-weight:600;white-space:pre-line}
.dv-status-tile-link{cursor:pointer}
.dv-status-tile-link:hover{border-color:rgba(255,255,255,.38)}
.dv-status-tile-link:focus-visible{outline:2px solid #7db8ff;
outline-offset:2px}
.dv-status-close{display:block;margin:.65rem auto 0;padding:.45rem 1.1rem;
border:1px solid rgba(255,255,255,.35);border-radius:999px;
background:none;color:inherit;font:inherit;cursor:pointer}
.dv-status-close:focus-visible{outline:2px solid #7db8ff;outline-offset:2px}
@media(max-width:430px){.dv-statusbar{gap:.3rem;
padding-right:max(.42rem,env(safe-area-inset-right));
padding-left:max(.42rem,env(safe-area-inset-left));
font-size:.74rem}.dv-status-side{gap:.3rem}.dv-status-ssid{max-width:4.2rem}}
"""

HTML = """
<div class="dv-statusbar" id="dvStatusbar" role="status"
 aria-label="État de la carte" hidden>
 <span class="dv-status-side dv-status-left">
  <span class="dv-status-item" id="dvStatusCpu" title="Processeur">
   <span class="dv-status-icon" aria-hidden="true"><svg class="dv-cpu-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><g fill="#c7d0d8"><rect x="6.2" y="1" width="1.8" height="3.4" rx=".8"/><rect x="6.2" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="6.2" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="6.2" width="3.4" height="1.8" rx=".8"/><rect x="9.4" y="1" width="1.8" height="3.4" rx=".8"/><rect x="9.4" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="9.4" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="9.4" width="3.4" height="1.8" rx=".8"/><rect x="12.6" y="1" width="1.8" height="3.4" rx=".8"/><rect x="12.6" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="12.6" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="12.6" width="3.4" height="1.8" rx=".8"/><rect x="15.8" y="1" width="1.8" height="3.4" rx=".8"/><rect x="15.8" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="15.8" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="15.8" width="3.4" height="1.8" rx=".8"/></g><rect x="4" y="4" width="16" height="16" rx="2" fill="#4caf50"/><rect x="7" y="7" width="10" height="10" rx="1.6" fill="#263746"/><rect x="9" y="9" width="6" height="6" rx="1.2" fill="#3d556b"/></svg></span><span>—</span></span>
  <span class="dv-status-item" id="dvStatusRam" title="Mémoire vive">
   <span class="dv-status-icon" aria-hidden="true"><svg class="dv-ram-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><g transform="rotate(-45 12 12)"><rect x="2" y="7.6" width="20" height="8.8" rx=".8" fill="#8bd450"/><rect x="2" y="13.4" width="20" height="3" fill="#69b83f"/><g fill="#263746"><rect x="3.8" y="8.8" width="3.6" height="3.6"/><rect x="9.2" y="8.8" width="3.6" height="3.6"/><rect x="14.6" y="8.8" width="3.6" height="3.6"/></g><g fill="#5b6b7a"><rect x="4.9" y="9.9" width="1.4" height="1.4"/><rect x="10.3" y="9.9" width="1.4" height="1.4"/><rect x="15.7" y="9.9" width="1.4" height="1.4"/></g><g fill="#f4c542"><rect x="3" y="15.6" width="1.3" height="1.5"/><rect x="5.6" y="15.6" width="1.3" height="1.5"/><rect x="8.2" y="15.6" width="1.3" height="1.5"/><rect x="13.4" y="15.6" width="1.3" height="1.5"/><rect x="16" y="15.6" width="1.3" height="1.5"/><rect x="18.6" y="15.6" width="1.3" height="1.5"/></g><rect x="11" y="14.6" width="1.8" height="2.4" fill="#0b1118"/></g></svg></span><span>—</span></span>
  <span class="dv-status-item" id="dvStatusLoad" title="Charge système">
   <span class="dv-status-icon" aria-hidden="true"><svg class="dv-load-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="3" y="3" width="18" height="14" rx="1.6" fill="#9aa7b4"/><rect x="5" y="5" width="14" height="10" fill="#05080a"/><polyline points="5.6,10 9,10 10.4,6.8 12,13.2 13.4,8.6 14.4,10 18.4,10" fill="none" stroke="#22c55e" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><rect x="10.6" y="17" width="2.8" height="1.8" fill="#9aa7b4"/><rect x="6.5" y="19" width="11" height="1.8" rx=".8" fill="#c7d0d8"/></svg></span><span>—</span></span>
  <span class="dv-status-item" id="dvStatusDisk" title="Carte SD">
   <span class="dv-status-icon" aria-hidden="true"><svg class="dv-disk-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M3 6.2A1.7 1.7 0 0 1 4.7 4.5h4.1l2 2.2h8.5A1.7 1.7 0 0 1 21 8.4v1.1H3z" fill="currentColor"/><rect x="2.6" y="9" width="18.8" height="11" rx="2" fill="currentColor"/><g fill="#fff"><ellipse cx="12" cy="12.1" rx="3.5" ry="1.2"/><path d="M8.5 13.2v1.5c0 .66 1.57 1.2 3.5 1.2s3.5-.54 3.5-1.2v-1.5c0 .66-1.57 1.2-3.5 1.2s-3.5-.54-3.5-1.2z"/><path d="M8.5 15.6v1.5c0 .66 1.57 1.2 3.5 1.2s3.5-.54 3.5-1.2v-1.5c0 .66-1.57 1.2-3.5 1.2s-3.5-.54-3.5-1.2z"/></g></svg></span><span>—</span></span>
 </span>
 <span class="dv-status-item dv-status-onair" id="dvStatusOnAir"
  title="Aucun flux en cours"><span class="dv-status-dot"></span>ON AIR</span>
 <span class="dv-status-side dv-status-right">
  <span class="dv-status-item" id="dvStatusBt" title="Bluetooth">
   <span class="dv-status-icon" aria-hidden="true"><svg class="dv-bt-icon" viewBox="0 0 24 32" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v26M12 3l8 7-8 6 8 6-8 7M12 16L4 9m8 7l-8 7"/></svg></span><span>—</span></span>
  <span class="dv-status-item" id="dvStatusWifi" title="Wi-Fi">
   <span class="dv-status-icon" aria-hidden="true"><svg class="dv-wifi-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true" focusable="false"><path d="M3 10a13 13 0 0 1 18 0"/><path d="M6.5 13.5a8.5 8.5 0 0 1 11 0"/><path d="M9.8 17a4 4 0 0 1 4.4 0"/><circle cx="12" cy="20" r="1.8" fill="currentColor" stroke="none"/></svg></span><span class="dv-status-ssid" id="dvStatusWifiSsid" hidden></span><span>—</span></span>
  <span class="dv-status-item" id="dvStatusBattery"
   title="Batterie estimée">
   <span class="dv-status-icon" aria-hidden="true"><svg class="dv-battery-icon" viewBox="0 0 28 16" aria-hidden="true" focusable="false"><rect x="1.5" y="2.5" width="22" height="11" rx="3" fill="none" stroke="currentColor" stroke-width="2"/><rect class="dv-battery-fill" x="4" y="5" width="17" height="6" rx="1.5" fill="currentColor"/><path d="M25.5 6v4" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/><polygon points="13,4 9.5,9 12.3,9 11,12 15.5,7.2 12.7,7.2" fill="#0b1118"/></svg></span><span>—</span></span>
 </span>
 <button class="dv-status-toggle" id="dvStatusToggle" type="button"
  aria-expanded="false" aria-controls="dvStatusPanel"
  aria-label="Afficher l'état de la carte en détail"
  title="Tirer vers le bas ou toucher pour le détail">▾</button>
</div>
<div class="dv-status-panel" id="dvStatusPanel" hidden
 role="region" aria-label="État de la carte en détail">
 <div class="dv-status-grid">
  <div class="dv-status-tile"><span class="dv-status-icon" aria-hidden="true"><svg class="dv-cpu-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><g fill="#c7d0d8"><rect x="6.2" y="1" width="1.8" height="3.4" rx=".8"/><rect x="6.2" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="6.2" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="6.2" width="3.4" height="1.8" rx=".8"/><rect x="9.4" y="1" width="1.8" height="3.4" rx=".8"/><rect x="9.4" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="9.4" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="9.4" width="3.4" height="1.8" rx=".8"/><rect x="12.6" y="1" width="1.8" height="3.4" rx=".8"/><rect x="12.6" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="12.6" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="12.6" width="3.4" height="1.8" rx=".8"/><rect x="15.8" y="1" width="1.8" height="3.4" rx=".8"/><rect x="15.8" y="19.6" width="1.8" height="3.4" rx=".8"/><rect x="1" y="15.8" width="3.4" height="1.8" rx=".8"/><rect x="19.6" y="15.8" width="3.4" height="1.8" rx=".8"/></g><rect x="4" y="4" width="16" height="16" rx="2" fill="#4caf50"/><rect x="7" y="7" width="10" height="10" rx="1.6" fill="#263746"/><rect x="9" y="9" width="6" height="6" rx="1.2" fill="#3d556b"/></svg></span><span><b>Processeur</b><span id="dvDetailCpu">—</span></span></div>
  <div class="dv-status-tile"><span class="dv-status-icon" aria-hidden="true"><svg class="dv-ram-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><g transform="rotate(-45 12 12)"><rect x="2" y="7.6" width="20" height="8.8" rx=".8" fill="#8bd450"/><rect x="2" y="13.4" width="20" height="3" fill="#69b83f"/><g fill="#263746"><rect x="3.8" y="8.8" width="3.6" height="3.6"/><rect x="9.2" y="8.8" width="3.6" height="3.6"/><rect x="14.6" y="8.8" width="3.6" height="3.6"/></g><g fill="#5b6b7a"><rect x="4.9" y="9.9" width="1.4" height="1.4"/><rect x="10.3" y="9.9" width="1.4" height="1.4"/><rect x="15.7" y="9.9" width="1.4" height="1.4"/></g><g fill="#f4c542"><rect x="3" y="15.6" width="1.3" height="1.5"/><rect x="5.6" y="15.6" width="1.3" height="1.5"/><rect x="8.2" y="15.6" width="1.3" height="1.5"/><rect x="13.4" y="15.6" width="1.3" height="1.5"/><rect x="16" y="15.6" width="1.3" height="1.5"/><rect x="18.6" y="15.6" width="1.3" height="1.5"/></g><rect x="11" y="14.6" width="1.8" height="2.4" fill="#0b1118"/></g></svg></span><span><b>Mémoire vive</b><span id="dvDetailRam">—</span></span></div>
  <div class="dv-status-tile"><span class="dv-status-icon" aria-hidden="true"><svg class="dv-load-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><rect x="3" y="3" width="18" height="14" rx="1.6" fill="#9aa7b4"/><rect x="5" y="5" width="14" height="10" fill="#05080a"/><polyline points="5.6,10 9,10 10.4,6.8 12,13.2 13.4,8.6 14.4,10 18.4,10" fill="none" stroke="#22c55e" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><rect x="10.6" y="17" width="2.8" height="1.8" fill="#9aa7b4"/><rect x="6.5" y="19" width="11" height="1.8" rx=".8" fill="#c7d0d8"/></svg></span><span><b>Charge système</b><span id="dvDetailLoad">—</span></span></div>
  <div class="dv-status-tile"><span class="dv-status-icon" aria-hidden="true"><svg class="dv-disk-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M3 6.2A1.7 1.7 0 0 1 4.7 4.5h4.1l2 2.2h8.5A1.7 1.7 0 0 1 21 8.4v1.1H3z" fill="currentColor"/><rect x="2.6" y="9" width="18.8" height="11" rx="2" fill="currentColor"/><g fill="#fff"><ellipse cx="12" cy="12.1" rx="3.5" ry="1.2"/><path d="M8.5 13.2v1.5c0 .66 1.57 1.2 3.5 1.2s3.5-.54 3.5-1.2v-1.5c0 .66-1.57 1.2-3.5 1.2s-3.5-.54-3.5-1.2z"/><path d="M8.5 15.6v1.5c0 .66 1.57 1.2 3.5 1.2s3.5-.54 3.5-1.2v-1.5c0 .66-1.57 1.2-3.5 1.2s-3.5-.54-3.5-1.2z"/></g></svg></span><span><b>Carte SD</b><span id="dvDetailDisk">—</span></span></div>
  <div class="dv-status-tile" id="dvDetailOnAirTile" hidden><span class="dv-status-icon" aria-hidden="true">●</span><span><b>Diffusion</b><span id="dvDetailOnAir">Aucun flux en cours</span></span></div>
  <div class="dv-status-tile"><span class="dv-status-icon" aria-hidden="true"><svg class="dv-bt-icon" viewBox="0 0 24 32" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v26M12 3l8 7-8 6 8 6-8 7M12 16L4 9m8 7l-8 7"/></svg></span><span><b>Bluetooth</b><span id="dvDetailBt">—</span></span></div>
  <div class="dv-status-tile"><span class="dv-status-icon" aria-hidden="true"><svg class="dv-wifi-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true" focusable="false"><path d="M3 10a13 13 0 0 1 18 0"/><path d="M6.5 13.5a8.5 8.5 0 0 1 11 0"/><path d="M9.8 17a4 4 0 0 1 4.4 0"/><circle cx="12" cy="20" r="1.8" fill="currentColor" stroke="none"/></svg></span><span><b>Wi-Fi</b><span id="dvDetailWifi">—</span></span></div>
  <div class="dv-status-tile"><span class="dv-status-icon" aria-hidden="true"><svg class="dv-battery-icon" viewBox="0 0 28 16" aria-hidden="true" focusable="false"><rect x="1.5" y="2.5" width="22" height="11" rx="3" fill="none" stroke="currentColor" stroke-width="2"/><rect class="dv-battery-fill" x="4" y="5" width="17" height="6" rx="1.5" fill="currentColor"/><path d="M25.5 6v4" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/><polygon points="13,4 9.5,9 12.3,9 11,12 15.5,7.2 12.7,7.2" fill="#0b1118"/></svg></span><span><b>Batterie</b><span id="dvDetailBattery">Estimée</span></span></div>
 </div>
 <button class="dv-status-close" id="dvStatusClose" type="button">Refermer ↑</button>
</div>

"""


def _setting(key, default):
    """Surcharge operateur relue a chaud, sinon valeur versionnee."""
    value = dvconfig.operator_value(key)
    if value is not None:
        return value
    return CONF.get(key, default)


def settings():
    try:
        refresh = int(_setting("DV_STATUS_BAR_REFRESH_SEC", "30"))
    except (TypeError, ValueError):
        refresh = 30
    if refresh not in REFRESH_CHOICES:
        refresh = 30
    display = _setting("DV_STATUS_BAR_DISPLAY", "persistent")
    if display not in DISPLAY_CHOICES:
        display = "persistent"
    try:
        hide_after = int(_setting("DV_STATUS_BAR_HIDE_SEC", "8"))
    except (TypeError, ValueError):
        hide_after = 8
    return {
        "enabled": _setting("DV_STATUS_BAR_ENABLED", "1") != "0",
        "refresh_sec": refresh,
        "display": display,
        "hide_after_sec": max(3, min(60, hide_after)),
    }


def battery_capacity_mah():
    """Capacité déclarée par l'opérateur, 5 000 mAh par défaut."""
    try:
        capacity = int(_setting("DV_BATTERY_CAPACITY_MAH", "5000"))
    except (TypeError, ValueError):
        capacity = 5000
    return max(100, min(100000, capacity))


def battery_estimate_settings():
    """Point de depart declare : charge %, instant, actif ou non."""
    try:
        start = int(_setting("DV_BATTERY_START_PERCENT", "100"))
    except (TypeError, ValueError):
        start = 100
    try:
        epoch = int(_setting("DV_BATTERY_START_EPOCH", "0"))
    except (TypeError, ValueError):
        epoch = 0
    return {"enabled": _setting("DV_BATTERY_ESTIMATE", "1") != "0",
            "start_percent": max(0, min(100, start)),
            "start_epoch": max(0, epoch)}


def _battery_state_path():
    return CONF.get("DV_RUN_DIR", "/run/droneviewer") + \
        "/battery-estimate.json"


def battery_estimate_tick(load1, dt_sec, now=None):
    """Integre un echantillon analytics deja pris, rien de plus.

    Calibration mesuree : decharge %/h = (2500 / capacite) x
    (6,0 + 6,0 x charge). En mAh consommes, la capacite se
    simplifie : 150 + 150 x charge mAh/h. Pente recalee le
    2026-12-30 sur Qilive 2500 mAh : 96 % a 10 h 48, 61 % a
    14 h 04, estimation alors a 58-59 % avec 6,4. Quelques operations et
    une ecriture minuscule en memoire volatile par echantillon
    existant ; aucun minuteur, aucun processus, aucune SD.
    """
    settings = battery_estimate_settings()
    if not settings["enabled"] or load1 is None:
        return None
    now = int(time.time()) if now is None else int(now)
    anchor = "%d:%d" % (settings["start_epoch"],
                        settings["start_percent"])
    state = _json(_battery_state_path())
    consumed = 0.0
    if state.get("anchor") == anchor:
        try:
            consumed = max(0.0, float(state.get("consumed_mah", 0)))
        except (TypeError, ValueError):
            consumed = 0.0
    dt = max(0.0, min(float(dt_sec or 0), 900.0))
    load = max(0.0, min(float(load1), 8.0))
    consumed += (150.0 + 150.0 * load) * dt / 3600.0
    try:
        path = _battery_state_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.tmp.%d" % (path, os.getpid())
        with open(tmp, "w") as f:
            json.dump({"anchor": anchor,
                       "consumed_mah": round(consumed, 3),
                       "updated": now}, f)
        os.replace(tmp, path)
    except OSError:
        pass
    return consumed


def _battery_estimate(capacity_mah):
    """Pourcentage estime depuis le depart declare, ou None."""
    settings = battery_estimate_settings()
    if not settings["enabled"]:
        return None
    anchor = "%d:%d" % (settings["start_epoch"],
                        settings["start_percent"])
    state = _json(_battery_state_path())
    consumed = 0.0
    if state.get("anchor") == anchor:
        try:
            consumed = max(0.0, float(state.get("consumed_mah", 0)))
        except (TypeError, ValueError):
            consumed = 0.0
    remaining = capacity_mah * settings["start_percent"] / 100.0 \
        - consumed
    return max(0, min(100, round(100.0 * remaining / capacity_mah)))


def _save_operator_values(values):
    """Persiste des clés opérateur sans toucher aux autres lignes."""
    path = CONF["DV_OPERATOR_CONF_FILE"]
    try:
        with open(path) as f:
            lines = f.readlines()
    except OSError:
        lines = []
    keys = {key for key, _value, _comment in values}
    lines = [line for line in lines
             if line.strip().split("=", 1)[0].strip() not in keys]
    for key, value, comment in values:
        lines.append('%s="%s" # %s\n' % (key, value, comment))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.tmp.%d.%d" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w") as f:
        f.writelines(lines)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    try:
        dfd = os.open(os.path.dirname(path) or ".", os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass
    with _lock:
        _cache["ts"] = 0.0


def save_settings(enabled, refresh, display, hide_after):
    """Persiste les quatre réglages de la barre de statut."""
    refresh = int(refresh)
    if refresh not in REFRESH_CHOICES:
        raise ValueError("actualisation inconnue")
    if display not in DISPLAY_CHOICES:
        raise ValueError("affichage inconnu")
    hide_after = max(3, min(60, int(hide_after)))
    _save_operator_values([
        ("DV_STATUS_BAR_ENABLED", "1" if enabled else "0",
         "barre de statut portail/admin : 1 affichee, 0 masquee"),
        ("DV_STATUS_BAR_REFRESH_SEC", str(refresh),
         "actualisation barre de statut : 30, 60 ou 2 temps reel deconseille"),
        ("DV_STATUS_BAR_DISPLAY", display,
         "barre de statut : persistent ou auto masquage"),
        ("DV_STATUS_BAR_HIDE_SEC", str(hide_after),
         "masquage automatique barre de statut, secondes"),
    ])
    return settings()


def save_battery_capacity(capacity_mah, start_percent=100,
                          estimate_enabled=True):
    """Persiste capacite et charge de depart declarees.

    Enregistrer relance l'estimation depuis la charge declaree a
    cet instant : c'est le geste operateur au branchement d'une
    batterie pleine, ou a la lecture de son afficheur.
    """
    capacity = int(capacity_mah)
    if not 100 <= capacity <= 100000:
        raise ValueError("capacité batterie hors limites")
    start = int(start_percent)
    if not 0 <= start <= 100:
        raise ValueError("charge de départ hors limites")
    _save_operator_values([
        ("DV_BATTERY_CAPACITY_MAH", str(capacity),
         "capacité déclarée de la batterie externe, mAh"),
        ("DV_BATTERY_START_PERCENT", str(start),
         "charge de la batterie au branchement, pour cent"),
        ("DV_BATTERY_START_EPOCH", str(int(time.time())),
         "instant du branchement declare, epoch"),
        ("DV_BATTERY_ESTIMATE", "1" if estimate_enabled else "0",
         "estimation batterie dans la barre de statut"),
    ])
    try:
        os.unlink(_battery_state_path())
    except OSError:
        pass
    return battery_capacity_mah()


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _json(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _cpu_percent(previous):
    """Pourcentage depuis la collecte precedente, sans attente."""
    for line in _read("/proc/stat").splitlines():
        if not line.startswith("cpu "):
            continue
        values = [int(v) for v in line.split()[1:]]
        total = sum(values)
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        percent = None
        if previous and total > previous[0]:
            percent = round(max(0.0, min(100.0, 100.0 * (
                1.0 - (idle - previous[1]) / (total - previous[0])))), 0)
        return percent, (total, idle)
    return None, previous


def _ram_percent():
    mem = {}
    for line in _read("/proc/meminfo").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                mem[parts[0][:-1]] = int(parts[1])
            except ValueError:
                pass
    if not mem.get("MemTotal"):
        return None
    return round(100.0 * (1.0 - mem.get("MemAvailable", 0)
                          / mem["MemTotal"]), 0)


def _clean_ssid(value):
    """SSID affichable, borne et sans caractere de controle."""
    if not isinstance(value, str):
        return None
    value = "".join(ch for ch in value.strip()
                    if ch.isprintable())[:32].strip()
    return value or None


def _wifi(board):
    """Qualite approximative et SSID (barre compacte et detail).

    Le SSID client n'est donne que si le lien client (ou
    l'Internet Gateway en point d'acces seul) est attache ;
    le SSID du point d'acces seulement quand il est emis.
    Aucune adresse ne sort.
    """
    mode = board.get("mode")
    clients = board.get("ap_clients")
    uplink = board.get("uplink")
    if not isinstance(uplink, dict):
        uplink = {}
    client_ssid = None
    if uplink.get("attached") and (
            (mode in ("client", "ap_client")
             and uplink.get("kind") == "client")
            or (mode == "ap" and uplink.get("kind") == "ig")):
        client_ssid = _clean_ssid(uplink.get("ssid"))
    elif mode == "client" and board.get("client_ip"):
        # En cliente seule, le gestionnaire ne remplit pas uplink :
        # le SSID attache est a la racine de l'etat, avec son IP.
        client_ssid = _clean_ssid(board.get("ssid"))
    ap_ssid = (_clean_ssid(board.get("ap_ssid"))
               if mode in ("ap", "ap_client") else None)
    signal = None
    quality = None
    for line in _read("/proc/net/wireless").splitlines():
        if ":" not in line:
            continue
        fields = line.split(":", 1)[1].split()
        if len(fields) >= 3:
            try:
                quality = float(fields[1].rstrip("."))
                signal = float(fields[2].rstrip("."))
            except ValueError:
                pass
            break
    percent = None
    if signal is not None and -100 < signal < 0:
        percent = round(max(0.0, min(100.0,
                                     (signal + 90.0) * 100.0 / 60.0)), 0)
    elif quality is not None and quality > 0:
        percent = round(max(0.0, min(100.0, quality)), 0)
    labels = {"client": "cliente", "ap": "point d'accès",
              "ap_client": "point d'accès + cliente"}
    detail = labels.get(mode, "mode inconnu")
    if mode in ("ap", "ap_client") and isinstance(clients, int):
        detail += ", %d spectateur(s)" % clients
    if signal is not None and -100 < signal < 0:
        detail += ", signal %.0f dBm" % signal
    expanded = [detail]
    if client_ssid:
        expanded.append("%s de « %s »" % (
            "Internet Gateway cliente"
            if mode == "ap" else "cliente", client_ssid))
    elif mode in ("client", "ap_client"):
        expanded.append("cliente en recherche")
    if ap_ssid:
        expanded.append("point d'accès « %s »" % ap_ssid)
    return {"percent": percent, "mode": mode, "clients": clients,
            "client_ssid": client_ssid, "ap_ssid": ap_ssid,
            "detail": detail,
            "detail_expanded": ", ".join(expanded)}


def _parse_hci_devinfo(raw):
    """Champs utiles de HCIGETDEVINFO, sans adresse ni nom.

    La structure noyau hci_dev_info place les drapeaux a
    l'octet 16 et les dix compteurs hci_dev_stats a l'octet 52 :
    erreurs reception/emission, commandes, evenements, ACL,
    SCO, octets recus et emis. Seuls drapeaux, erreurs et
    evenements servent ici.
    """
    if len(raw) < 92:
        return None
    flags = struct.unpack_from("I", raw, 16)[0]
    stats = struct.unpack_from("10I", raw, 52)
    return {
        "up": bool(flags & 0x01),
        "running": bool(flags & 0x04),
        "connectable": bool(flags & 0x08),   # PSCAN
        "discoverable": bool(flags & 0x10),  # ISCAN
        "errors": stats[0] + stats[1],
        "events": stats[3],
        "bytes": stats[8] + stats[9],
    }


def _hci_snapshot():
    """Etat et connexions HCI en lecture seule, sans scan.

    Deux ioctl bornes sur hci0 : informations du controleur et
    nombre de connexions. Aucune adresse n'est conservee, le
    descripteur est ferme aussitot et tout echec rend None pour
    retomber sur l'etat sysfs sobre.
    """
    if not hasattr(socket, "AF_BLUETOOTH"):
        return None
    try:
        sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW,
                             socket.BTPROTO_HCI)
    except OSError:
        return None
    try:
        raw = bytearray(96)
        struct.pack_into("H", raw, 0, 0)
        fcntl.ioctl(sock.fileno(), 0x800448D3, raw, True)  # HCIGETDEVINFO
        info = _parse_hci_devinfo(bytes(raw))
        if info is None:
            return None
        raw = bytearray(4 + 16 * 32)
        struct.pack_into("HH", raw, 0, 0, 16)
        fcntl.ioctl(sock.fileno(), 0x800448D4, raw, True)  # HCIGETCONNLIST
        info["connected"] = min(16, struct.unpack_from("H", raw, 2)[0])
        return info
    except OSError:
        return None
    finally:
        sock.close()


def _bluetooth_rssi(connected):
    """RSSI du lien lie le plus faible, agrege sans identite.

    Appele seulement si le noyau voit au moins une connexion,
    au plus quatre appareils, resultat garde trente secondes.
    Les adresses lues pour interroger BlueZ sont jetees dans
    cette fonction ; aucun scan n'est lance, donc aucun appareil
    de passage n'est reveille pour la barre de statut.
    """
    if not connected:
        return None
    now = time.monotonic()
    cached = _cache.get("bluetooth_rssi")
    if cached and now - cached[0] < 30.0:
        return cached[1]
    rssi = None
    try:
        out = subprocess.run(
            ["bluetoothctl", "devices", "Connected"],
            capture_output=True, text=True, timeout=1).stdout
        addresses = re.findall(
            r"^Device ([0-9A-Fa-f:]{17})\b", out, re.M)[:4]
        values = []
        for address in addresses:
            info = subprocess.run(
                ["bluetoothctl", "info", address],
                capture_output=True, text=True, timeout=1).stdout
            match = re.search(r"^\s*RSSI:\s*(-?\d+)", info, re.M)
            if match:
                values.append(int(match.group(1)))
        if values:
            rssi = min(values)
    except (OSError, subprocess.TimeoutExpired):
        rssi = None
    _cache["bluetooth_rssi"] = (now, rssi)
    return rssi


def _bluetooth(previous=None):
    """Mesure Bluetooth honnete, sans nom ni adresse.

    Sans appareil lie, il n'existe pas de signal a mesurer sans
    scanner, ce que la barre ne fera jamais : on affiche alors
    l'etat reel du controleur, le nombre d'appareils lies, les
    erreurs HCI et l'activite en evenements par minute. Avec un
    appareil lie, le RSSI le plus faible donne une vraie jauge.
    """
    present = os.path.isdir("/sys/class/bluetooth/hci0")
    blocked = False
    try:
        for name in os.listdir("/sys/class/rfkill"):
            base = "/sys/class/rfkill/" + name
            if _read(base + "/type").strip() == "bluetooth":
                blocked = (_read(base + "/soft").strip() == "1"
                           or _read(base + "/state").strip() == "0")
                break
    except OSError:
        pass
    hci = _hci_snapshot() if present and not blocked else None
    active = bool(present and not blocked
                  and (hci is None or (hci["up"] and hci["running"])))
    connected = hci["connected"] if hci else None
    rssi = _bluetooth_rssi(connected) if active else None
    percent = None
    if rssi is not None and -100 < rssi < 0:
        percent = round(max(0.0, min(100.0,
                                     (rssi + 90.0) * 100.0 / 60.0)), 0)
    now = time.monotonic()
    errors_delta = None
    activity = None
    state = None
    if hci:
        state = (now, hci["errors"], hci["events"])
        if previous:
            elapsed = now - previous[0]
            if elapsed >= 5.0 and hci["errors"] >= previous[1]:
                errors_delta = hci["errors"] - previous[1]
            if elapsed >= 5.0 and hci["events"] >= previous[2]:
                activity = round((hci["events"] - previous[2])
                                 * 60.0 / elapsed, 0)
    ready = bool(active and hci and hci["discoverable"]
                 and hci["connectable"])
    if not present:
        detail, compact, level = "absent", "off", "bad"
    elif blocked:
        detail, compact, level = "bloqué par le système", "off", "bad"
    elif not active:
        detail, compact, level = "arrêté", "off", "bad"
    else:
        parts = []
        if connected:
            parts.append("%d appareil(s) lié(s)" % connected)
        elif connected == 0:
            parts.append("prêt, aucun appareil lié")
        else:
            parts.append("actif")
        if hci and hci["discoverable"]:
            parts.append("visible")
        if rssi is not None:
            parts.append("signal %d dBm" % rssi)
        if hci:
            parts.append("%d erreur(s)" % hci["errors"])
        if activity is not None:
            parts.append("activité %.0f évén./min" % activity)
        detail = ", ".join(parts)
        compact = ("%d lié(s)" % connected if connected else "prêt")
        if percent is not None and percent <= 34:
            level = "bad"
        elif (percent is not None and percent <= 59) or not ready \
                or errors_delta:
            level = "warn"
        else:
            level = "ok"
    return {"active": active, "present": present, "ready": ready,
            "connected": connected, "rssi": rssi, "percent": percent,
            "errors": hci["errors"] if hci else None,
            "errors_delta": errors_delta,
            "activity_per_min": activity,
            "compact": compact, "level": level, "detail": detail,
            "_state": state}

def _battery():
    """Jauge reelle si le materiel en expose une, sinon inconnu.

    La capacité déclarée dans Admin Système Alimentation est
    rappelée telle quelle ; elle ne devient jamais un pourcentage
    inventé sans jauge ni calibration.
    """
    capacity_mah = battery_capacity_mah()
    base = "/sys/class/power_supply"
    try:
        names = sorted(os.listdir(base))
    except OSError:
        names = []
    for name in names:
        kind = _read(os.path.join(base, name, "type")).strip()
        if kind != "Battery":
            continue
        capacity = _read(os.path.join(base, name, "capacity")).strip()
        status = _read(os.path.join(base, name, "status")).strip()
        try:
            percent = max(0, min(100, int(capacity)))
        except ValueError:
            percent = None
        return {"percent": percent, "measured": percent is not None,
                "estimated": False, "capacity_mah": capacity_mah,
                "detail": status or "jauge matérielle"}
    percent = _battery_estimate(capacity_mah)
    if percent is None:
        return {"percent": None, "measured": False,
                "estimated": False, "capacity_mah": capacity_mah,
                "detail": "estimation coupée · %s mAh déclarés"
                          % f"{capacity_mah:,}".replace(",", " ")}
    return {"percent": percent, "measured": False,
            "estimated": True, "capacity_mah": capacity_mah,
            "detail": "~%d %% estimé · %s mAh déclarés"
                      % (percent,
                         f"{capacity_mah:,}".replace(",", " "))}


def _disk():
    """Occupation de la carte SD, mesuree sur le dossier media.

    Pourcentage occupe facon df : utilise / (utilise + libre
    disponible). Une seule lecture statvfs, aucun parcours de
    fichiers, donc aucun cout pendant le direct.
    """
    for path in (CONF.get("DV_MEDIA_DIR"), "/"):
        if not path:
            continue
        try:
            st = os.statvfs(path)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = total - st.f_bfree * st.f_frsize
        if total <= 0:
            continue
        percent = round(100.0 * used / max(1, used + free), 0)
        return {"percent": percent,
                "free_gb": round(free / 1e9, 1),
                "total_gb": round(total / 1e9, 1),
                "detail": ("%.0f %% occupé · %.1f Go libres sur %.1f Go"
                           % (percent, free / 1e9, total / 1e9)
                           ).replace(".", ",")}
    return {"percent": None, "free_gb": None, "total_gb": None,
            "detail": "occupation inconnue"}


_demo_service_cache = {"ts": 0.0, "active": False}


def _demo_service_active():
    """Service demo reellement actif, cache cinq secondes.

    L'etat publie seul peut etre perime : une demo arretee par
    systemd avant ce correctif laissait "en cours" derriere
    elle, et ON AIR restait faux ou vrai a tort selon la
    lecture. Le service tranche, comme dans le portail.
    """
    now = time.monotonic()
    if now - _demo_service_cache["ts"] < 5.0:
        return _demo_service_cache["active"]
    try:
        result = subprocess.run(
            ["systemctl", "is-active", "droneviewer-demo.service"],
            capture_output=True, text=True, timeout=3)
        active = result.stdout.strip() == "active"
    except Exception:
        active = False
    _demo_service_cache.update(ts=now, active=active)
    return active


def _demo_active(demo, service_active=None):
    """Vrai si la demo tourne : etat publie et service actif.

    demo.py publie {"state": "en cours", "active": true} ; les
    anciennes versions ne publiaient que l'etat texte, d'ou la
    double lecture. Sans etat "en cours", aucun appel systeme :
    le cas courant, sans demo, ne coute rien.
    """
    claimed = bool(demo.get("active") or demo.get("running")
                   or str(demo.get("state") or "")
                   .startswith("en cours"))
    if not claimed:
        return False
    if service_active is None:
        service_active = _demo_service_active()
    return bool(service_active)


def _collect(current_settings):
    board = _json(CONF["DV_RUN_DIR"] + "/state.json")
    demo = _json(CONF["DV_RUN_DIR"] + "/demo-state.json")
    cpu, cpu_state = _cpu_percent(_cache.get("cpu"))
    _cache["cpu"] = cpu_state
    try:
        load = round(os.getloadavg()[0], 2)
    except OSError:
        load = None
    bluetooth = _bluetooth(_cache.get("bluetooth"))
    _cache["bluetooth"] = bluetooth.pop("_state", None)
    stream = bool(board.get("stream_active"))
    demo_active = _demo_active(demo)
    return {
        "enabled": current_settings["enabled"],
        "refresh_sec": current_settings["refresh_sec"],
        "display": current_settings["display"],
        "hide_after_sec": current_settings["hide_after_sec"],
        "cpu_percent": cpu,
        "ram_percent": _ram_percent(),
        "load1": load,
        "cpu_count": os.cpu_count() or 1,
        "on_air": stream or demo_active,
        "on_air_detail": ("flux en cours" if stream else
                          "démo en cours" if demo_active else
                          "aucun flux en cours"),
        "disk": _disk(),
        "bluetooth": bluetooth,
        "wifi": _wifi(board),
        "battery": _battery(),
        "collected_at": int(time.time()),
    }


def payload():
    """Etat partage, collecte au plus une fois par fenetre cache."""
    current = settings()
    if not current["enabled"]:
        return {"enabled": False, "refresh_sec": 60,
                "display": current["display"],
                "hide_after_sec": current["hide_after_sec"]}
    ttl = 2.0 if current["refresh_sec"] == 2 else 10.0
    now = time.monotonic()
    with _lock:
        if (_cache["data"] is not None and _cache["ttl"] == ttl
                and now - _cache["ts"] < ttl):
            data = dict(_cache["data"])
            data.update(current)
            return data
        data = _collect(current)
        _cache.update(ts=now, ttl=ttl, data=data)
        return dict(data)


def html():
    """Barre visible des le HTML servi quand elle est activee.

    Elle ne doit pas attendre le premier sondage reussi pour
    apparaitre : un fetch lent, refuse ou en cache navigateur
    laissait l'administration sans barre alors que le reglage
    etait actif et persistant. Le script ne fait ensuite que
    remplir les valeurs, ou masquer si le reglage est coupe.
    """
    if settings().get("enabled"):
        visible = HTML.replace(
            'id="dvStatusbar" role="status"\n aria-label="État de la carte" hidden>',
            'id="dvStatusbar" role="status"\n aria-label="État de la carte">', 1)
        # Reserve immediatement la place de la barre et du bouton
        # Portail, sans attendre le premier sondage de statut.
        return visible + ("<script>document.body.classList.add"
                          "('dv-statusbar-on');</script>\n")
    return HTML


def script(endpoint, admin_links=False):
    """Script autonome, sans bibliotheque, borné par le reglage.

    admin_links n'est vrai que dans l'administration : chaque
    tuile dépliée y renvoie alors au bloc correspondant, ouvert.
    Le portail public garde des tuiles purement informatives.
    """
    return """
<script>(function(){
var bar=document.getElementById('dvStatusbar');if(!bar)return;
var adminLinks=%s;
var timer=null,hideTimer=null,current=null;
function set(id,text,title,dim){var e=document.getElementById(id);if(!e)return;
e.lastElementChild.textContent=text;if(title)e.title=title;
e.classList.toggle('dv-status-dim',!!dim);}
function pct(v){return v===null||v===undefined?'—':Math.round(v)+'%%';}
function armHide(){clearTimeout(hideTimer);bar.classList.remove('dv-status-hidden');
if(current&&current.display==='auto'){hideTimer=setTimeout(function(){
bar.classList.add('dv-status-hidden');},(current.hide_after_sec||8)*1000);}}
['pointermove','pointerdown','touchstart','keydown'].forEach(function(n){
document.addEventListener(n,armHide,{passive:true});});
var panel=document.getElementById('dvStatusPanel');
var toggle=document.getElementById('dvStatusToggle');
function setOpen(open){if(!panel)return;panel.hidden=!open;
if(toggle){toggle.setAttribute('aria-expanded',String(open));
toggle.textContent=open?'▴':'▾';
toggle.setAttribute('aria-label',open?
"Masquer l'état de la carte en détail":
"Afficher l'état de la carte en détail");}
if(open)bar.classList.remove('dv-status-hidden');else armHide();}
function isOpen(){return panel&&!panel.hidden;}
if(toggle)toggle.addEventListener('click',function(e){
e.stopPropagation();setOpen(!isOpen());});
var closeBtn=document.getElementById('dvStatusClose');
if(closeBtn)closeBtn.addEventListener('click',function(){
setOpen(false);if(toggle)toggle.focus();});
var dragY=null,dragged=false;
function dragStart(e){dragY=e.clientY;dragged=false;}
function dragEnd(e){if(dragY===null)return;var dy=e.clientY-dragY;
dragY=null;if(Math.abs(dy)>24){dragged=true;
setOpen(dy>0);setTimeout(function(){dragged=false;},50);}}
[bar,panel].forEach(function(el){if(!el)return;
el.addEventListener('pointerdown',dragStart);
el.addEventListener('pointerup',dragEnd);
el.addEventListener('pointercancel',function(){dragY=null;});});
if(adminLinks){
var targets={
dvDetailCpu:['systeme','services','Services techniques'],
dvDetailRam:['systeme','services','Services techniques'],
dvDetailLoad:['systeme','services','Services techniques'],
dvDetailDisk:['direct','enregistrement','Enregistrement SD'],
dvDetailOnAir:['direct','now-playing','Now playing'],
dvDetailBt:['systeme','motdepasse',"Accès à l'administration"],
dvDetailWifi:['direct','mode','Mode Wi-Fi'],
dvDetailBattery:['systeme','alimentation','Alimentation']};
Object.keys(targets).forEach(function(detailId){
var detailEl=document.getElementById(detailId);
var tile=detailEl&&detailEl.closest('.dv-status-tile');
if(!tile)return;
var target=targets[detailId];
tile.classList.add('dv-status-tile-link');
tile.setAttribute('role','button');
tile.setAttribute('tabindex','0');
tile.title='Ouvrir le bloc '+target[2];
tile.setAttribute('aria-label','Ouvrir le bloc '+target[2]);
function go(){if(dragged)return;setOpen(false);
if(window.dvGo){window.dvGo(target[0],target[1]);
var summary=document.getElementById(target[1]);
if(summary)setTimeout(function(){
summary.scrollIntoView({block:'start'});
if(summary.focus)summary.focus({preventScroll:true});},60);}
else location.href=(location.pathname.indexOf('/admin')===0?
'/admin':'/')+'#'+target[1];}
tile.addEventListener('click',function(e){
e.stopPropagation();go();});
tile.addEventListener('keydown',function(e){
if(e.key==='Enter'||e.key===' '){e.preventDefault();go();}});});}
bar.addEventListener('click',function(e){
if(dragged||e.target===toggle)return;setOpen(!isOpen());});
document.addEventListener('keydown',function(e){
if(e.key==='Escape'&&isOpen()){setOpen(false);
if(toggle)toggle.focus();}});

function level(id,cls){var e=document.getElementById(id);if(!e)return;
e.classList.remove('dv-ok','dv-warn','dv-bad');
if(cls)e.classList.add(cls);}
function lowGood(v,warn,bad){if(v===null||v===undefined)return '';
return v>=bad?'dv-bad':(v>=warn?'dv-warn':'dv-ok');}
function highGood(v,warn,bad){if(v===null||v===undefined)return '';
return v<=bad?'dv-bad':(v<=warn?'dv-warn':'dv-ok');}
function detail(id,text){var e=document.getElementById(id);
if(e)e.textContent=text;}
function goNum(v){return Number(v).toFixed(1).replace('.',',');}
function diskDetail(disk){
if(!disk||disk.percent===null||disk.percent===undefined||
disk.free_gb===null||disk.free_gb===undefined||
disk.total_gb===null||disk.total_gb===undefined)
return (disk&&disk.detail)||'Occupation inconnue';
return Math.round(disk.percent)+' %% occupé\\n'+
goNum(disk.free_gb)+' Go libres sur '+goNum(disk.total_gb)+' Go';}

function apply(d){current=d;if(!d.enabled){setOpen(false);bar.hidden=true;
document.body.classList.remove('dv-statusbar-on');return;}
bar.hidden=false;document.body.classList.add('dv-statusbar-on');
set('dvStatusCpu',pct(d.cpu_percent),'Processeur');
set('dvStatusRam',pct(d.ram_percent),'Mémoire vive');
var disk=d.disk||{};set('dvStatusDisk',pct(disk.percent),
'Carte SD '+(disk.detail||''));
set('dvStatusLoad',d.load1===null||d.load1===undefined?'—':
Number(d.load1).toFixed(2),'Charge système sur 1 minute');
var air=document.getElementById('dvStatusOnAir');
air.hidden=!d.on_air;air.classList.toggle('on',!!d.on_air);air.title=d.on_air_detail||'';var airTile=document.getElementById('dvDetailOnAirTile');if(airTile)airTile.hidden=!d.on_air;
var bt=d.bluetooth||{};set('dvStatusBt',
bt.percent===null||bt.percent===undefined?
(bt.compact||(bt.active?'prêt':'off')):pct(bt.percent),
'Bluetooth '+(bt.detail||''),!bt.active);
var wifi=d.wifi||{};var wifiSsid=(wifi.mode==='client'||
wifi.mode==='ap_client')?wifi.client_ssid:null;
var ssidEl=document.getElementById('dvStatusWifiSsid');
if(ssidEl){ssidEl.textContent=wifiSsid||'';ssidEl.hidden=!wifiSsid;}
set('dvStatusWifi',pct(wifi.percent),
'Wi-Fi '+(wifiSsid?'cliente de \u00ab '+wifiSsid+' \u00bb, ':'')+
(wifi.detail||''),!wifi.mode);
var bat=d.battery||{};set('dvStatusBattery',
bat.percent===null||bat.percent===undefined?'—':
(bat.estimated?'~':'')+pct(bat.percent),
'Batterie '+(bat.detail||'estimée'),false);
var fills=document.querySelectorAll('.dv-battery-fill');
for(var i=0;i<fills.length;i++)fills[i].setAttribute('width',
bat.percent===null||bat.percent===undefined?0:
Math.max(0,Math.min(17,17*bat.percent/100)));
detail('dvDetailCpu',pct(d.cpu_percent)+' utilisé');
detail('dvDetailRam',pct(d.ram_percent)+' utilisée');
detail('dvDetailDisk',diskDetail(disk));
detail('dvDetailLoad',d.load1===null||d.load1===undefined?'—':
Number(d.load1).toFixed(2)+' sur 1 minute');
detail('dvDetailOnAir',d.on_air?
(d.on_air_detail||'Flux en cours'):'Aucun flux en cours');
detail('dvDetailBt',bt.detail||(bt.active?'Actif':'Inactif'));
detail('dvDetailWifi',pct(wifi.percent)+
((wifi.detail_expanded||wifi.detail)?' — '+(wifi.detail_expanded||wifi.detail):''));
detail('dvDetailBattery',bat.detail||
(bat.measured?pct(bat.percent):'Estimée'));
level('dvStatusCpu',lowGood(d.cpu_percent,60,85));
level('dvDetailCpu',lowGood(d.cpu_percent,60,85));
level('dvStatusRam',lowGood(d.ram_percent,70,90));
level('dvDetailRam',lowGood(d.ram_percent,70,90));
var loadRatio=(d.load1===null||d.load1===undefined)?null:
d.load1/Math.max(1,d.cpu_count||1);
level('dvStatusDisk',lowGood(disk.percent,80,92));
level('dvDetailDisk',lowGood(disk.percent,80,92));
level('dvStatusLoad',lowGood(loadRatio,0.7,1.01));
level('dvDetailLoad',lowGood(loadRatio,0.7,1.01));
var btLevel=bt.level==='ok'?'dv-ok':bt.level==='warn'?'dv-warn':
bt.level==='bad'?'dv-bad':'';
level('dvStatusBt',btLevel);
level('dvDetailBt',btLevel);
level('dvStatusWifi',wifi.mode?highGood(wifi.percent,59,34):'dv-bad');
level('dvDetailWifi',wifi.mode?highGood(wifi.percent,59,34):'dv-bad');
level('dvStatusBattery',highGood(bat.percent,39,19));
level('dvDetailBattery',highGood(bat.percent,39,19));
if(!isOpen())armHide();}
var endpoint=%r;
if(endpoint.charAt(0)!=='/'){endpoint=(location.pathname.indexOf('/admin')===0
?'/admin/':'/')+endpoint;}
function poll(){fetch(endpoint,{cache:'no-store',credentials:'same-origin'})
.then(function(r){if(!r.ok)throw new Error(r.status);return r.json();})
.then(function(d){apply(d);clearTimeout(timer);
timer=setTimeout(poll,Math.max(2,d.refresh_sec||30)*1000);})
.catch(function(){if(endpoint!=='/api/status.json'){
endpoint='/api/status.json';clearTimeout(timer);
timer=setTimeout(poll,1000);return;}
clearTimeout(timer);timer=setTimeout(poll,10000);});}
poll();})();
</script>
""" % ("true" if admin_links else "false", endpoint)
