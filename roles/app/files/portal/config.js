// droneviewer - configuration du portail (overlay image, flux "dji")
// Aucune ressource externe : le portail doit fonctionner sur l'AP sans Internet.
window.DV_CONFIG = {
  // URLs WHEP essayees dans l'ordre jusqu'a la premiere qui repond.
  // go2rtc (defaut)   : http://<hote>:1984/api/webrtc?src=dji
  // MediaMTX          : http://<hote>:8889/dji/whep
  whepUrls: ["/api/webrtc"],
  reconnectDelayMs: 3000
};
