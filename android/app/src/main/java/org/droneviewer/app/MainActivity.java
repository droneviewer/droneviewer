package org.droneviewer.app;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.net.wifi.WifiConfiguration;
import android.net.wifi.WifiManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileWriter;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Enumeration;

/**
 * droneviewer Android, sans root.
 *
 * Hotspot local Android (SSID et mot de passe generes par le
 * systeme), serveur video go2rtc embarque (RTMP en entree,
 * WebRTC en sortie), page spectateur servie en HTTP.
 * Pas de portail captif systeme ni de DNS force : impossibles
 * sans root, les accompagnants ouvrent l'adresse affichee.
 */
public class MainActivity extends Activity {
    private TextView status;
    private Button toggle;
    private WifiManager.LocalOnlyHotspotReservation reservation;
    private Process go2rtc;
    private ServerSocket httpServer;
    private volatile boolean running;
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(48, 48, 48, 48);
        TextView title = new TextView(this);
        title.setText("droneviewer");
        title.setTextSize(28);
        layout.addView(title);
        TextView intro = new TextView(this);
        intro.setText("Partagez le vol avec vos accompagnants : "
                + "hotspot local, flux DJI en RTMP, video dans "
                + "leur navigateur, mode Cardboard inclus.\n");
        layout.addView(intro);
        toggle = new Button(this);
        toggle.setText("Demarrer le partage");
        toggle.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                if (running) stopAll(); else startAll();
            }
        });
        layout.addView(toggle);
        status = new TextView(this);
        status.setTextSize(16);
        layout.addView(status);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(layout);
        setContentView(scroll);
        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{
                    Manifest.permission.ACCESS_FINE_LOCATION}, 1);
        }
        setStatus("Pret. Android 10 et ulterieur, sans root.");
    }

    private void setStatus(final String text) {
        ui.post(new Runnable() {
            @Override public void run() { status.setText(text); }
        });
    }

    private void startAll() {
        WifiManager wifi = (WifiManager) getApplicationContext()
                .getSystemService(WIFI_SERVICE);
        try {
            wifi.startLocalOnlyHotspot(
                    new WifiManager.LocalOnlyHotspotCallback() {
                        @Override
                        public void onStarted(
                                WifiManager.LocalOnlyHotspotReservation r) {
                            reservation = r;
                            WifiConfiguration config = r.getWifiConfiguration();
                            running = true;
                            ui.post(new Runnable() {
                                @Override public void run() {
                                    toggle.setText("Arreter le partage");
                                }
                            });
                            startGo2rtc();
                            startHttp();
                            String ip = localIp();
                            setStatus("Hotspot actif\n"
                                    + "SSID : " + config.SSID + "\n"
                                    + "Mot de passe : " + config.preSharedKey + "\n\n"
                                    + "Accompagnants : connectez-vous a ce "
                                    + "Wi-Fi puis ouvrez http://" + ip + "/\n\n"
                                    + "Telephone pilote : connectez-vous au "
                                    + "meme Wi-Fi, DJI Fly > Transmission > "
                                    + "RTMP, 720P, URL :\n"
                                    + "rtmp://" + ip + ":1935/dji");
                        }

                        @Override
                        public void onFailed(int reason) {
                            setStatus("Hotspot refuse par Android "
                                    + "(raison " + reason + "). Verifiez "
                                    + "la localisation et reessayez.");
                        }

                        @Override
                        public void onStopped() {
                            running = false;
                        }
                    }, null);
        } catch (Exception e) {
            setStatus("Demarrage impossible : " + e.getMessage());
        }
    }

    private void stopAll() {
        running = false;
        if (reservation != null) reservation.close();
        if (go2rtc != null) go2rtc.destroy();
        try {
            if (httpServer != null) httpServer.close();
        } catch (Exception ignored) {
        }
        toggle.setText("Demarrer le partage");
        setStatus("Partage arrete.");
    }

    /** go2rtc embarque : RTMP 1935 entree, WebRTC sortie. */
    private void startGo2rtc() {
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    File config = new File(getFilesDir(), "go2rtc.yaml");
                    FileWriter writer = new FileWriter(config);
                    writer.write("api:\n  listen: \":1984\"\n"
                            + "rtmp:\n  listen: \":1935\"\n"
                            + "webrtc:\n  listen: \":8555\"\n"
                            + "streams:\n  dji:\n");
                    writer.close();
                    String binary = getApplicationInfo().nativeLibraryDir
                            + "/libgo2rtc.so";
                    go2rtc = new ProcessBuilder(binary, "-config",
                            config.getAbsolutePath())
                            .redirectErrorStream(true).start();
                    BufferedReader reader = new BufferedReader(
                            new InputStreamReader(go2rtc.getInputStream()));
                    while (reader.readLine() != null) {
                        // journal go2rtc ignore, statut dans l'app
                    }
                } catch (Exception e) {
                    setStatus("Serveur video en echec : " + e.getMessage());
                }
            }
        }).start();
    }

    /** Page spectateur : video WebRTC plein ecran + SBS. */
    private void startHttp() {
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    httpServer = new ServerSocket(8080);
                    while (running) {
                        final Socket socket = httpServer.accept();
                        new Thread(new Runnable() {
                            @Override public void run() {
                                serve(socket);
                            }
                        }).start();
                    }
                } catch (Exception ignored) {
                }
            }
        }).start();
    }

    private void serve(Socket socket) {
        try {
            BufferedReader reader = new BufferedReader(
                    new InputStreamReader(socket.getInputStream()));
            String line = reader.readLine();
            String path = "/";
            if (line != null && line.split(" ").length > 1) {
                path = line.split(" ")[1];
            }
            while ((line = reader.readLine()) != null
                    && !line.isEmpty()) {
                // en-tetes ignores
            }
            OutputStream out = socket.getOutputStream();
            if (path.startsWith("/api/webrtc")) {
                proxyWhep(reader, out);
            } else {
                byte[] body = PORTAL.getBytes(StandardCharsets.UTF_8);
                out.write(("HTTP/1.1 200 OK\r\nContent-Type: "
                        + "text/html; charset=utf-8\r\nContent-Length: "
                        + body.length + "\r\n\r\n")
                        .getBytes(StandardCharsets.UTF_8));
                out.write(body);
            }
            out.flush();
            socket.close();
        } catch (Exception ignored) {
        }
    }

    /** Relais WHEP vers go2rtc, meme origine pour le navigateur. */
    private void proxyWhep(BufferedReader reader, OutputStream out)
            throws Exception {
        StringBuilder offer = new StringBuilder();
        char[] buffer = new char[4096];
        int read;
        // L'offre SDP tient dans un paquet local ; lecture borne.
        socketReadAll(reader, offer, buffer);
        Socket upstream = new Socket("127.0.0.1", 1984);
        OutputStream up = upstream.getOutputStream();
        byte[] body = offer.toString().getBytes(StandardCharsets.UTF_8);
        up.write(("POST /api/webrtc?src=dji HTTP/1.1\r\nHost: "
                + "127.0.0.1\r\nContent-Type: application/sdp\r\n"
                + "Content-Length: " + body.length + "\r\n\r\n")
                .getBytes(StandardCharsets.UTF_8));
        up.write(body);
        up.flush();
        BufferedReader upReader = new BufferedReader(
                new InputStreamReader(upstream.getInputStream()));
        String line;
        StringBuilder response = new StringBuilder();
        while ((line = upReader.readLine()) != null) {
            response.append(line).append("\r\n");
            if (line.isEmpty()) break;
        }
        StringBuilder answer = new StringBuilder();
        while ((line = upReader.readLine()) != null) {
            answer.append(line).append("\r\n");
        }
        byte[] answerBytes = answer.toString()
                .getBytes(StandardCharsets.UTF_8);
        out.write(("HTTP/1.1 201 Created\r\nContent-Type: "
                + "application/sdp\r\nContent-Length: "
                + answerBytes.length + "\r\n\r\n")
                .getBytes(StandardCharsets.UTF_8));
        out.write(answerBytes);
        upstream.close();
    }

    private void socketReadAll(BufferedReader reader,
                               StringBuilder offer, char[] buffer)
            throws Exception {
        // Lecture jusqu'a fin de l'offre SDP (ligne a=... finale).
        String line;
        while ((line = reader.readLine()) != null) {
            offer.append(line).append("\r\n");
            if (line.startsWith("a=ssrc") || line.startsWith("a=mid")) {
                // derniere ligne probable, on laisse le navigateur
                // fermer ou on s'arrete sur ligne vide suivante
            }
            if (offer.length() > 65536) break;
            if (!reader.ready() && offer.length() > 200) break;
        }
    }

    private String localIp() {
        try {
            Enumeration<NetworkInterface> interfaces =
                    NetworkInterface.getNetworkInterfaces();
            while (interfaces.hasMoreElements()) {
                NetworkInterface iface = interfaces.nextElement();
                Enumeration<InetAddress> addresses =
                        iface.getInetAddresses();
                while (addresses.hasMoreElements()) {
                    InetAddress address = addresses.nextElement();
                    if (address instanceof Inet4Address
                            && !address.isLoopbackAddress()) {
                        return address.getHostAddress();
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return "192.168.43.1";
    }

    private static final String PORTAL =
            "<!doctype html><html lang=\"fr\"><head>"
            + "<meta charset=\"utf-8\">"
            + "<meta name=\"viewport\" content=\"width=device-width,"
            + "initial-scale=1\">"
            + "<title>droneviewer</title><style>"
            + "body{margin:0;background:#0b0f14;color:#eef4f9;"
            + "font-family:system-ui,sans-serif;text-align:center}"
            + "video{width:100vw;height:78vh;object-fit:contain;"
            + "background:#000}"
            + "button{background:#1f8fff;color:#fff;border:0;"
            + "border-radius:999px;padding:.7rem 1.3rem;margin:.4rem;"
            + "font-weight:700}</style></head><body>"
            + "<video id=\"v\" autoplay muted playsinline></video>"
            + "<p id=\"msg\">Connexion au flux…</p>"
            + "<button onclick=\"sbs()\">Mode Cardboard (SBS)</button>"
            + "<button onclick=\"fs()\">Plein ecran</button>"
            + "<script>"
            + "var pc=new RTCPeerConnection();"
            + "pc.addTransceiver('video',{direction:'recvonly'});"
            + "pc.ontrack=function(e){document.getElementById('v')"
            + ".srcObject=e.streams[0];"
            + "document.getElementById('msg').textContent='En direct';};"
            + "pc.createOffer().then(function(o){"
            + "return pc.setLocalDescription(o).then(function(){"
            + "return fetch('/api/webrtc',{method:'POST',"
            + "headers:{'Content-Type':'application/sdp'},"
            + "body:o.sdp});});}).then(function(r){return r.text();})"
            + ".then(function(sdp){return pc.setRemoteDescription("
            + "{type:'answer',sdp:sdp});}).catch(function(e){"
            + "document.getElementById('msg').textContent="
            + "'Pas de video pour le moment : le pilote doit lancer "
            + "le flux RTMP.';});"
            + "function fs(){var v=document.getElementById('v');"
            + "if(v.requestFullscreen)v.requestFullscreen();}"
            + "function sbs(){var v=document.getElementById('v');"
            + "v.style.width='50vw';v.style.float='left';"
            + "var c=v.cloneNode();c.style.float='right';"
            + "c.srcObject=v.srcObject;document.body.insertBefore(c,v);"
            + "fs();}"
            + "</script></body></html>";
}
