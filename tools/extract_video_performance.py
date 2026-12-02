#!/usr/bin/env python3
"""Extract user-supplied video face weights/pose on CPU; no camera or actuators."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import time

import cv2
import numpy as np


def screen_roll_proxy(frame,landmarks):
    """Horizontal screen/UI lines estimate camera roll; not world head pose."""
    edges=cv2.Canny(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),60,140)
    h,w=edges.shape
    if landmarks:
        x=[p.x*w for p in landmarks];y=[p.y*h for p in landmarks]
        x0,x1=max(0,int(min(x)-20)),min(w,int(max(x)+20))
        y0,y1=max(0,int(min(y)-20)),min(h,int(max(y)+20));edges[y0:y1,x0:x1]=0
    lines=cv2.HoughLinesP(edges,1,np.pi/720,threshold=45,minLineLength=int(w*.4),maxLineGap=15)
    values=[]
    for line in [] if lines is None else lines[:,0]:
        x0,y0,x1,y1=map(float,line);angle=np.arctan2(y1-y0,x1-x0)
        angle=(angle+np.pi/2)%np.pi-np.pi/2
        if abs(angle)<np.deg2rad(12):values.append((angle,np.hypot(x1-x0,y1-y0)))
    if len(values)<2:return np.nan
    values.sort();half=sum(length for _,length in values)/2;accumulated=0.
    for angle,length in values:
        accumulated+=length
        if accumulated>=half:return float(angle)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    args=parser.parse_args();root=args.root.resolve()
    config=json.loads((root/'configs/perception/face_landmarker.json').read_text())
    model=root/config['model'];digest=hashlib.sha256(model.read_bytes()).hexdigest()
    if digest!=config['sha256']:raise ValueError('Face Landmarker model hash mismatch')
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions,vision
    options=vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(model),delegate=BaseOptions.Delegate.CPU),
        running_mode=vision.RunningMode.VIDEO,num_faces=1,output_face_blendshapes=True,
        output_facial_transformation_matrixes=True,min_face_detection_confidence=.5,
        min_face_presence_confidence=.5,min_tracking_confidence=.5)
    with (root/'configs/schemas/blendshape_channels_61.csv').open() as f:order=next(csv.reader(f))[2:54]
    lookup={name[0].lower()+name[1:]:j for j,name in enumerate(order)}
    args.output.mkdir(parents=True,exist_ok=False)
    capture=cv2.VideoCapture(str(args.input))
    if not capture.isOpened():raise RuntimeError('Cannot decode supplied video')
    records=[];matrices=[];times=[];valid=[];roll_proxy=[];last_ms=-1;fallback=0;categories=set();started=time.monotonic()
    fps=float(capture.get(cv2.CAP_PROP_FPS));size=None
    try:
        with vision.FaceLandmarker.create_from_options(options) as detector:
            while True:
                ok,frame=capture.read()
                if not ok:break
                size=[frame.shape[1],frame.shape[0]]
                seconds=float(capture.get(cv2.CAP_PROP_POS_MSEC))/1000
                if not np.isfinite(seconds) or times and seconds<=times[-1]:
                    seconds=times[-1]+1/fps if times else 0.;fallback+=1
                stamp=max(last_ms+1,int(round(seconds*1000)));last_ms=stamp
                rgb=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB)
                result=detector.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB,data=rgb),stamp)
                weights=np.zeros(52);rotation=np.eye(3)
                good=len(result.face_blendshapes)==1 and len(result.facial_transformation_matrixes)==1
                if good:
                    for category in result.face_blendshapes[0]:
                        categories.add(category.category_name)
                        if category.category_name in lookup:weights[lookup[category.category_name]]=category.score
                    raw=np.asarray(result.facial_transformation_matrixes[0])[:3,:3]
                    u,_,v=np.linalg.svd(raw);rotation=u@v
                    if np.linalg.det(rotation)<0:u[:,-1]*=-1;rotation=u@v
                    good=bool(np.isfinite(weights).all() and np.isfinite(rotation).all())
                roll_proxy.append(screen_roll_proxy(frame,result.face_landmarks[0] if result.face_landmarks else None))
                records.append(weights);matrices.append(rotation);times.append(seconds);valid.append(good)
                if len(times)%120==0:print(json.dumps(dict(frames=len(times),valid=sum(valid),elapsed_s=round(time.monotonic()-started,1))),flush=True)
    finally:capture.release()
    if not records or not any(valid):raise RuntimeError('No usable face observations in supplied video')
    np.savez_compressed(args.output/'observation.npz',weights=np.asarray(records),rotation=np.asarray(matrices),
                        times=np.asarray(times),valid=np.asarray(valid),screen_roll_rad=np.asarray(roll_proxy),channel_names=np.asarray(order))
    metadata=dict(schema_version='vivis-video-face-observation-1.0',source_video=str(args.input.resolve()),
        source_video_sha256=hashlib.sha256(args.input.read_bytes()).hexdigest(),model_sha256=digest,
        observation_sha256=hashlib.sha256((args.output/'observation.npz').read_bytes()).hexdigest(),
        backend='MediaPipe FaceLandmarker CPU; decoded video file only',decoded_size=size,source_fps=fps,
        frames=len(records),valid_frames=sum(valid),valid_ratio=sum(valid)/len(valid),
        timestamp_fallback_frames=fallback,first_pts_s=times[0],last_pts_s=times[-1],
        unavailable_blendshapes=[name for name in order if name[0].lower()+name[1:] not in categories],
        camera_roll_proxy_valid_ratio=float(np.isfinite(roll_proxy).mean()),
        pose_reference='relative camera orientation; not a calibrated robot neck pose',
        elapsed_s=time.monotonic()-started,actual_camera_or_actuator_opened=False)
    (args.output/'metadata.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(metadata,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':main()
