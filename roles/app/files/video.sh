#!/bin/sh
# Moteur par defaut : go2rtc (latence la plus faible en simulation).
# MediaMTX reste basculable via l'admin (video_engine=mediamtx).
ENGINE=$(python3 -c "import json;print(json.load(open('/etc/droneviewer/config.json')).get('video_engine','go2rtc'))" 2>/dev/null || echo go2rtc)
if [ "$ENGINE" = "mediamtx" ]; then
  exec /usr/local/bin/mediamtx /etc/droneviewer/mediamtx.yml
else
  exec /usr/local/bin/go2rtc -config /etc/droneviewer/go2rtc.yaml
fi
