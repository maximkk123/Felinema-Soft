"""Auxiliary local-motion diagnostics; not an artistic or semantic quality judge."""
from pathlib import Path


def inspect_local_motion(path: Path) -> dict:
    """Subtract robust global affine motion from tracked points across a clip.

    Camera translation/rotation/zoom fit one affine model. Independently moving
    objects yield tracked residuals outside that model. Compression noise and
    tracking failures are suppressed by a forward/backward consistency check.
    The report never claims visual review, scene semantics or model provenance.
    """
    try:
        import cv2
        import numpy as np
    except ImportError:
        return {"status":"inconclusive", "reason":"Для диагностики объектов установите optional extra vision (OpenCV).", "visual_reviewed":False}
    cap=cv2.VideoCapture(str(path))
    frames=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if not cap.isOpened() or frames<4:
        cap.release()
        return {"status":"rejected", "reason":"Клип не декодируется или содержит менее четырёх кадров.", "visual_reviewed":False}
    indices=np.linspace(0,frames-1,min(13,frames),dtype=int)
    images=[]
    for index in indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES,int(index)); ok,frame=cap.read()
        if not ok: continue
        height,width=frame.shape[:2]
        frame=cv2.resize(frame,(min(480,width),max(2,round(height*min(480,width)/width))))
        images.append(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY))
    cap.release()
    reports=[]
    for before,after in zip(images,images[1:]):
        features=cv2.goodFeaturesToTrack(before,maxCorners=600,qualityLevel=.01,minDistance=4,blockSize=7)
        if features is None or len(features)<8: continue
        forward,found,_=cv2.calcOpticalFlowPyrLK(before,after,features,None,winSize=(21,21),maxLevel=3)
        backward,returned,_=cv2.calcOpticalFlowPyrLK(after,before,forward,None,winSize=(21,21),maxLevel=3)
        valid=(found[:,0]>0)&(returned[:,0]>0)&(np.linalg.norm(backward[:,0]-features[:,0],axis=1)<.8)
        source=features[:,0][valid];target=forward[:,0][valid]
        if len(source)<8: continue
        affine,inliers=cv2.estimateAffinePartial2D(source,target,method=cv2.RANSAC,ransacReprojThreshold=.7,maxIters=2000,confidence=.99)
        if affine is None: continue
        expected=source@affine[:,:2].T+affine[:,2]
        residual=np.linalg.norm(target-expected,axis=1)
        local=residual>1.2
        reports.append({"tracked_points":len(source),"local_points":int(local.sum()),"local_fraction":round(float(local.mean()),5),
                        "residual_p90_px":round(float(np.percentile(residual,90)),4),
                        "median_global_motion_px":round(float(np.median(np.linalg.norm(expected-source,axis=1))),4)})
    qualifying=sum(r["local_points"]>=3 and r["local_fraction"]>=.04 for r in reports)
    enough=len(reports)>=2
    observed=enough and qualifying>=2
    return {"status":"local_motion_observed" if observed else "camera_or_static" if enough else "inconclusive",
            "reason":"Независимое движение обнаружено после компенсации камеры." if observed else "Не подтверждено независимое движение предметов; требуется просмотр/новая генерация.",
            "method":"sparse_forward_backward_flow_affine_residual_v1", "sampled_frames":len(images),"pairs":reports,
            "qualifying_pairs":qualifying,"visual_reviewed":False,"semantic_motion_verified":False}
