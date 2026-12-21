// droneviewer - configuration du portail (overlay image, flux "DrVr")
// Aucune ressource externe : le portail doit fonctionner sur l'AP sans Internet.
window.DV_CONFIG = {
  // URLs WHEP essayees dans l'ordre jusqu'a la premiere qui repond.
  // Relative au portail : aucun port en dur ici, les ports vivent
  // dans config/droneviewer.conf.
  whepUrls: ["/api/webrtc"],
  reconnectDelayMs: 3000
};
