"""Feed recorded frames to the real task adapter; never implement task decisions here."""
import json
import hashlib
import os
from pathlib import Path
import shutil


def replay(manifest, root, set_image, observe):
    spec = json.loads(Path(manifest).read_text(encoding='utf-8'))
    root = Path(root).resolve()
    events = []
    previous = -1
    for step in spec['frames']:
        timestamp = step['timestamp_ms']
        if timestamp < previous:
            raise ValueError('Replay timestamps must be monotonic')
        previous = timestamp
        frame = (root/step['image']).resolve()
        if not frame.is_relative_to(root) or not frame.is_file():
            raise ValueError('Invalid replay frame: '+str(frame))
        set_image(str(frame))
        actual = observe(step)
        event = dict(step, actual=actual)
        events.append(event)
        if actual != step['expected']:
            if report := os.environ.get('OK_WW_TEST_REPORT'):
                out = Path(report).parent/'screenshots'
                out.mkdir(exist_ok=True)
                digest = hashlib.sha256(frame.read_bytes()).hexdigest()[:16]
                shutil.copyfile(frame, out/(digest+frame.suffix))
                (out/'replay-failure.json').write_text(json.dumps(events, indent=2), encoding='utf-8')
            raise AssertionError(f"{timestamp}ms {frame.name}: expected {step['expected']!r}, got {actual!r}")
    if not events:
        raise ValueError('Replay must contain frames')
    return events
