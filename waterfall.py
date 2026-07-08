"""Phase 7 HAM STEM tool — "hear yourself on the waterfall".

Captures from the box's idle webcam mic (SPCA6350) rather than tapping the
live Digirig/CM108 RX audio: that device is held exclusive by
direwolf.service (confirmed via a direct `arecord` test — "Device or
resource busy" — not assumed), and this is a generic waterfall-display demo
for BYOD visitors, not a live-RX tap. Mic capture only runs while at least
one client is actually viewing the page (refcounted start/stop tied to
socketio connect/disconnect on a dedicated namespace), so there's no
always-on server-side microphone.
"""
import logging
import subprocess
import threading

import numpy as np

from extensions import socketio
from config import WATERFALL_AUDIO_DEVICE

SAMPLE_RATE = 48000
FRAME_SIZE = 2048              # samples/frame, ~43ms @ 48kHz
NUM_BINS = 96
FREQ_MIN, FREQ_MAX = 60, 8000  # demo audio-band waterfall, not full RF spectrum

log = logging.getLogger('waterfall')

_lock = threading.Lock()
_refcount = 0
_stop_event = None
_thread = None

_window = np.hanning(FRAME_SIZE)
_freqs = np.fft.rfftfreq(FRAME_SIZE, d=1.0 / SAMPLE_RATE)
_bin_edges = np.logspace(np.log10(FREQ_MIN), np.log10(FREQ_MAX), NUM_BINS + 1)
_valid = (_freqs >= FREQ_MIN) & (_freqs <= FREQ_MAX)
_valid_bin_idx = np.clip(np.searchsorted(_bin_edges, _freqs[_valid]) - 1, 0, NUM_BINS - 1)


def _row_from_frame(samples):
    mag = np.abs(np.fft.rfft(samples * _window))
    db = 20 * np.log10(mag + 1e-6)
    binned = np.full(NUM_BINS, -80.0)
    np.maximum.at(binned, _valid_bin_idx, db[_valid])
    return ((binned + 80) / 120).clip(0, 1).tolist()


def _capture_loop(stop_event):
    proc = None
    try:
        proc = subprocess.Popen(
            ['arecord', '-D', WATERFALL_AUDIO_DEVICE, '-f', 'S16_LE',
             '-r', str(SAMPLE_RATE), '-c', '1', '-t', 'raw', '-q', '-'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        log.warning('Waterfall mic capture started')
        frame_bytes = FRAME_SIZE * 2
        first = True
        while not stop_event.is_set():
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                if first:
                    socketio.emit('error', {'message': 'Mic capture unavailable'}, namespace='/waterfall')
                break
            first = False
            samples = np.frombuffer(buf, dtype='<i2').astype(np.float64)
            socketio.emit('row', {'bins': _row_from_frame(samples)}, namespace='/waterfall')
    except Exception as e:
        log.warning('Waterfall capture error: %s', e)
        socketio.emit('error', {'message': str(e)}, namespace='/waterfall')
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
        log.warning('Waterfall mic capture stopped')


@socketio.on('connect', namespace='/waterfall')
def _on_connect():
    global _refcount, _stop_event, _thread
    with _lock:
        _refcount += 1
        if _refcount == 1:
            _stop_event = threading.Event()
            _thread = threading.Thread(target=_capture_loop, args=(_stop_event,), daemon=True)
            _thread.start()


@socketio.on('disconnect', namespace='/waterfall')
def _on_disconnect():
    global _refcount, _stop_event, _thread
    with _lock:
        _refcount = max(0, _refcount - 1)
        if _refcount == 0 and _stop_event is not None:
            _stop_event.set()
            _stop_event = None
            _thread = None
