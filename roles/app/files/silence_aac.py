#!/usr/bin/env python3
"""Silent AAC track generator for the RTMP relay (YouTube option).

Emits one pre-encoded silent AAC-LC frame (48 kHz stereo, ADTS) every
1024 samples to stdout, paced in real time. go2rtc reads it as an
exec pipe source (ADTS format) and mixes it with the H.264 copy in
the separate DrVr_relay stream, so local viewers never get audio.
No ffmpeg, no transcoding: a few bytes every 21 ms.
"""
import sys
import time

# One silent AAC-LC 48 kHz stereo frame with ADTS header.
FRAME = bytes.fromhex("fff14c8001bffc211004608c1c")
PERIOD = 1024 / 48000.0


def main():
    out = sys.stdout.buffer
    next_t = time.monotonic()
    try:
        while True:
            out.write(FRAME)
            out.flush()
            next_t += PERIOD
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -1:
                next_t = time.monotonic()
    except (BrokenPipeError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    main()
