"""USB capture and YuNet detector for the isolated visual service. No actuator I/O."""
import math
import os
import hashlib
import json
import threading
import time
import numpy as np

from vivis.vision.policy import VERSION


def orient_frame(frame, rotation_deg, mirror_x=False):
    """Clockwise sensor-roll correction, before ALL preview/detector consumers.

    Cardinal rotations retain their exact old behavior. Small-angle correction
    keeps the optical centre and image dimensions; uncovered corners are black,
    rather than stretching, mirroring or inventing scene pixels.
    """
    import cv2
    if type(rotation_deg) not in (int,float) or not math.isfinite(rotation_deg) or not -360 <= rotation_deg <= 360:
        raise ValueError('Invalid camera rotation')
    if type(mirror_x) is not bool:raise ValueError('Invalid camera mirror')
    rotation=rotation_deg % 360
    if rotation in (90,180,270):
        frame=cv2.rotate(frame,{90:cv2.ROTATE_90_CLOCKWISE,180:cv2.ROTATE_180,270:cv2.ROTATE_90_COUNTERCLOCKWISE}[rotation])
    elif rotation:
        height,width=frame.shape[:2]
        matrix=cv2.getRotationMatrix2D(((width-1)/2,(height-1)/2),-rotation_deg,1.)
        frame=cv2.warpAffine(frame,matrix,(width,height),flags=cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT,borderValue=0)
    return cv2.flip(frame,1) if mirror_x else frame


def select_largest(faces, width, height, min_area_ratio=.002, score_threshold=.8,include_index=False):
    """Rank visible (clipped) bounding-box area. Aim at landmark eye midpoint."""
    candidates = []
    for index,row in enumerate([] if faces is None else faces):
        if len(row) < 15 or not all(math.isfinite(float(v)) for v in row):
            continue
        x, y, w, h = map(float, row[:4])
        score = float(row[14])
        if score < score_threshold or w <= 0 or h <= 0:
            continue
        x0, y0 = max(0., x), max(0., y)
        x1, y1 = min(float(width), x + w), min(float(height), y + h)
        area = max(0, x1 - x0) * max(0, y1 - y0)
        if area <= 0 or area / (width * height) < min_area_ratio:
            continue
        cx, cy = (float(row[4]) + float(row[6])) / 2, (float(row[5]) + float(row[7])) / 2
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        # Eye-line orientation is an image measurement, not absolute head pose.
        # Preserve the existing centre/ranking and let optional neck consumers
        # reject unreliable roll without losing normal x/y face tracking.
        ex1,ey1,ex2,ey2=map(float,row[4:8]);dx,dy=ex2-ex1,ey2-ey1
        eye_span=math.hypot(dx,dy)
        good_eyes=(x0<=ex1<=x1 and y0<=ey1<=y1 and x0<=ex2<=x1 and y0<=ey2<=y1
                   and eye_span>=max(6.,.1*(x1-x0)))
        eye_line_roll=.5*math.atan2(2*dx*dy,dx*dx-dy*dy) if good_eyes else None
        candidates.append({'bbox': [x0, y0, x1 - x0, y1 - y0],
                           'area_ratio': area / (width * height), 'score': score,
                           'eye_line_roll_rad':eye_line_roll,'eye_span_px':eye_span if math.isfinite(eye_span) else None,
                           'point': [cx, cy], 'x': 2 * cx / width - 1, 'y': 2 * cy / height - 1})
        if include_index:candidates[-1]['_row_index']=index
    return (max(candidates, key=lambda face: face['area_ratio']) if candidates else None), candidates


class LatestCamera:
    def __init__(self, config, progress=None):
        import cv2
        self.cv2 = cv2
        self.config = config
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.latest = None
        self.error = None
        self.sequence = 0
        device=config['device']
        if isinstance(device,str) and device.startswith('/dev/'):
            if not os.path.exists(device):
                raise RuntimeError('Camera device is missing: '+device+'; check USB connection and configured device path')
            if not os.access(device,os.R_OK|os.W_OK):
                raise RuntimeError('Camera device access denied: '+device+'; check video group/device ACL permissions')
        def trace(stage,**details):
            if progress is not None:progress(stage,**details)
        trace('camera_open_start',device=device)
        self.capture = cv2.VideoCapture(device, cv2.CAP_V4L2)
        if not self.capture.isOpened():
            self.capture.release()
            raise RuntimeError('Cannot open camera: '+str(device)+
                '; check competing processes with sudo fuser -v '+os.path.realpath(str(device))+
                ' and verify V4L2 format support. System camera services may restart after reboot.')
        trace('camera_open_complete')
        actions={}
        def matches(prop,value):
            observed=self.capture.get(prop)
            return type(observed) in (int,float) and math.isfinite(observed) and abs(observed-value)<1e-6
        def setting(name,prop,value,force=False):
            if not force and matches(prop,value):
                actions[name]='already_matches'
                trace('camera_setting_unchanged',property=name,value=value)
                return None
            trace('camera_setting_start',property=name,value=value)
            accepted=self.capture.set(prop,value)
            actions[name]='written' if accepted else 'not_accepted'
            trace('camera_setting_complete',property=name,accepted=accepted)
            return accepted
        setting('fourcc',cv2.CAP_PROP_FOURCC,cv2.VideoWriter_fourcc(*'MJPG'))
        # V4L2 applies a changed size only once both dimensions are supplied.
        resize=not (matches(cv2.CAP_PROP_FRAME_WIDTH,config['width'])
                    and matches(cv2.CAP_PROP_FRAME_HEIGHT,config['height']))
        setting('width',cv2.CAP_PROP_FRAME_WIDTH,config['width'],force=resize)
        setting('height',cv2.CAP_PROP_FRAME_HEIGHT,config['height'],force=resize)
        setting('fps',cv2.CAP_PROP_FPS,config['fps'])
        setting('buffersize',cv2.CAP_PROP_BUFFERSIZE,1)
        controls = {}
        for key, property_id in [('autofocus', cv2.CAP_PROP_AUTOFOCUS),
                                 ('backlight', cv2.CAP_PROP_BACKLIGHT),
                                 ('brightness', cv2.CAP_PROP_BRIGHTNESS),
                                 ('gain', cv2.CAP_PROP_GAIN)]:
            if key in config:
                value = config[key]
                if not isinstance(value, (int, float, bool)) or not math.isfinite(value):
                    self.capture.release()
                    raise ValueError('Invalid camera control: ' + key)
                accepted = setting(key,property_id,float(value))
                controls[key] = {'requested': value, 'accepted': accepted,
                                 'reported': self.capture.get(property_id), 'write_skipped': accepted is None}
        self.actual = {'width': self.capture.get(cv2.CAP_PROP_FRAME_WIDTH),
                       'height': self.capture.get(cv2.CAP_PROP_FRAME_HEIGHT),
                       'fps_requested': config['fps'], 'fps_reported': self.capture.get(cv2.CAP_PROP_FPS),
                       'controls': controls,'configuration_actions':actions}
        trace('camera_capture_start')
        self.capture_started=time.monotonic()
        self.thread = threading.Thread(target=self._capture, daemon=True, name='latest-usb-frame')
        self.thread.start()

    def _capture(self):
        while not self.stop.is_set():
            # Timestamp the beginning, not completion, of a potentially blocked
            # read. This is a host acquisition bound, not a sensor exposure stamp.
            stamp = time.monotonic()
            ok, frame = self.capture.read()
            if not ok:
                with self.lock:
                    self.error = 'Camera frame read failed'
                self.stop.wait(.1)
                continue
            frame=orient_frame(frame,self.config['rotation_deg'],self.config['mirror_x'])
            with self.lock:
                self.sequence += 1
                self.latest = (self.sequence, stamp, frame)
                self.error = None

    def get(self):
        with self.lock:
            return self.latest

    def close(self):
        self.stop.set()
        self.thread.join(timeout=1)
        # Avoid racing release() against a driver blocked in read(). The daemon
        # thread and process teardown close the descriptor if the camera hung.
        if not self.thread.is_alive():
            self.capture.release()


class FaceVision:
    def __init__(self, config, root):
        import cv2
        self.cv2 = cv2
        self.config = config
        cv2.setNumThreads(1)
        detector = config['detector']
        model_path = root / detector['model']
        manifest = json.loads((root / 'assets/models/yunet/manifest.json').read_text())
        if (not model_path.is_file()
                or hashlib.sha256(model_path.read_bytes()).hexdigest() != manifest['sha256']):
            raise RuntimeError('YuNet model missing or changed; restore the tracked assets/models/yunet files')
        self.detector = cv2.FaceDetectorYN.create(
            str(model_path), '', (320, 320), detector['score_threshold'], .3, 5000)

    def detect(self, sample):
        sequence, stamp, frame = sample
        begin = time.monotonic()
        max_width = self.config['detector']['max_width']
        height,width=frame.shape[:2]
        inference=frame
        if frame.shape[1] > max_width:
            scale = max_width / frame.shape[1]
            inference = self.cv2.resize(frame, (max_width, round(frame.shape[0] * scale)))
        frame = frame.copy()
        ih,iw=inference.shape[:2]
        self.detector.setInputSize((iw,ih))
        _, faces = self.detector.detect(inference)
        if faces is not None and len(faces) and (iw!=width or ih!=height):
            # Infer on a smaller image, but keep original-resolution preview,
            # landmark geometry and normalized control coordinates consistent.
            faces=np.asarray(faces,dtype=float).copy()
            faces[:,[0,2,4,6,8,10,12]]*=width/iw
            faces[:,[1,3,5,7,9,11,13]]*=height/ih
        selected, candidates = select_largest(
            faces, width, height, self.config['detector']['min_face_area_ratio'],
            self.config['detector']['score_threshold'],include_index=True)
        self.selected_face_row=(None if selected is None else np.asarray(faces[selected['_row_index']],dtype=np.float32).copy())
        for candidate in candidates:candidate.pop('_row_index',None)
        packet = {'schema_version': VERSION, 'sequence': sequence,
                  'timestamp_monotonic': stamp, 'target': selected,
                  'camera_transform': {k: self.config['camera'][k] for k in ('rotation_deg', 'mirror_x')}}
        for face in candidates:
            x, y, w, h = map(round, face['bbox'])
            color = (0, 220, 70) if face is selected else (100, 100, 100)
            self.cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
        if selected:
            self.cv2.drawMarker(frame, tuple(map(round, selected['point'])), (0, 220, 70),
                                self.cv2.MARKER_CROSS, 20, 2)
        self.cv2.drawMarker(frame, (width // 2, height // 2), (230, 180, 50), self.cv2.MARKER_CROSS, 16, 1)
        self.cv2.putText(frame, f'faces={len(candidates)} | largest visible area',
                         (10, 24), self.cv2.FONT_HERSHEY_SIMPLEX, .55, (0, 220, 70), 1)
        encoded, jpeg = self.cv2.imencode('.jpg', frame, [self.cv2.IMWRITE_JPEG_QUALITY, 80])
        if not encoded:
            raise RuntimeError('Cannot encode camera preview')
        return packet, jpeg.tobytes(), {'faces': len(candidates), 'size': [width, height],
                                       'processing_ms': (time.monotonic() - begin) * 1000}
