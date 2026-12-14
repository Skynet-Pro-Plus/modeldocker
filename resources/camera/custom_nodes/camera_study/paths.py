"""Camera-to-world transforms. World Y points down. The test subject is 5 units ahead."""
import math
import numpy as np

LOCKED = {"Static", "General", "Focus Change", "Timelapse Landscape", "Timelapse Human",
          "Timelapse Glam", "Low Shutter", "3D Rotation", "Buckle Up", "Overhead"}
OPTICAL = {"Zoom In", "Zoom Out", "Rapid Zoom In", "Rapid Zoom Out", "Crash Zoom In",
           "Crash Zoom Out", "YoYo Zoom", "Eating Zoom"}
EXTRA = {"Bullet Time", "Glam", "BTS", "Double Dolly", "Head Tracking", "Fisheye",
         "Through Object In", "Through Object Out", "Mouth In", "Eyes In", "Flying Cam Transition",
         "Car Grip", "Car Chasing", "Hyperlapse", "Object POV", "Road Rush", "Snorricam", "Incline"}
TIMINGS = ["Smooth", "Linear", "Ease in", "Ease out"]

def category(name):
    if name == "Static":
        return "Locked camera"
    if name in LOCKED:
        return "Prompt with fixed camera"
    if name in OPTICAL:
        return "Lens curve and prompt"
    if name in EXTRA:
        return "Partial path and prompt"
    return "Camera path and prompt"

def _ramp(v, low=0., high=1.):
    x = max(0., min(1., (v-low)/(high-low)))
    return x*x*(3.-2.*x)

def _ease(x, mode):
    if mode == "Linear":
        return x
    if mode == "Smooth":
        return _ramp(x)
    if mode == "Ease in":
        return x*x
    if mode == "Ease out":
        return 1.-(1.-x)**2
    raise ValueError("Unknown timing")

def _move(name, u, a):
    # Translation, pan, tilt-up, camera roll and relative focal length.
    x=y=z=pan=tilt=roll=0.
    zoom=1.
    p=u*a
    sign=-1 if name.endswith("Left") or name.endswith("Out") or name.endswith("Down") else 1
    wave=math.sin(math.pi*u)
    tau=math.tau
    if name in LOCKED or name == "Off" or not a:
        pass
    elif name in ("Dolly Left","Dolly Right"):
        x=sign*1.5*p
    elif name in ("Dolly In","Dolly Out"):
        z=sign*2.35*p
    elif name in ("Super Dolly In","Super Dolly Out"):
        z=sign*3.35*a*_ramp(u**1.4)
    elif name in ("Dolly Zoom In","Dolly Zoom Out"):
        z=sign*2.3*p
        zoom=(5.-z)/5.
    elif name in ("Pan Left","Pan Right"):
        pan=sign*27.*p
    elif name in ("Tilt Up","Tilt Down"):
        tilt=sign*18.*p
    elif name in ("Crane Up","Crane Down","Jib Up","Jib Down","Aerial Pullback"):
        d=3. if name.startswith("Crane") else 1.25
        y=-sign*d*p
        z=.4*a*wave + (0.55*p if sign<0 else 0.)
        if name=="Aerial Pullback":
            y=-4.2*p
            z=-4.6*p
        tilt=math.degrees(math.atan2(y,5.-z))*.9
    elif name=="Crane Over The Head":
        y=-2.65*p
        z=5.7*p
        tilt=-16.*a*wave
    elif name in ("Arc Left","Arc Right","360 Orbit","Bullet Time","Hero Cam","Lazy Susan","Glam"):
        angle={"Arc Left":-42.,"Arc Right":42.,"360 Orbit":360.,"Bullet Time":102.,
               "Hero Cam":67.,"Lazy Susan":145.,"Glam":-27.}[name]*p
        radius=5.-(.9*p if name=="Hero Cam" else 0.)
        x=radius*math.sin(math.radians(angle))
        z=5.-radius*math.cos(math.radians(angle))
        pan=-angle
        if name=="Hero Cam":
            y=.75*a*wave
            tilt=math.degrees(math.atan2(y,radius))
        if name=="Glam":
            zoom=1.+.19*p
    elif name in OPTICAL:
        v=u
        if name.startswith("Rapid"):
            v=_ramp(u,.02,.59)
        if name.startswith("Crash"):
            v=_ramp(u,.32,.48)
        if name=="YoYo Zoom":
            v=_ramp(u,.04,.41)-_ramp(u,.55,.97)
        if name=="Eating Zoom":
            v=_ramp(u,.19,.72)
        factor=1.75 if name.startswith("Zoom") else 2.45
        zoom=factor**(sign*a*v)
    elif name in ("Dutch Angle","Incline"):
        roll=(25. if name=="Dutch Angle" else -38.)*p
    elif name=="Whip Pan":
        pan=66.*a*_ramp(u,.33,.63)
    elif name=="Handheld":
        x=.09*a*(math.sin(2.1*tau*u)+.24*math.sin(5*tau*u))
        y=.065*a*math.sin(3.3*tau*u)
        pan=-7.*x
        tilt=5.*y
        roll=1.35*a*math.sin(1.6*tau*u)
    elif name=="Wiggle":
        x=.5*a*math.sin(3.*tau*u)*wave
        z=.9*p
        pan=-math.degrees(math.atan2(x,5.-z))
    elif name in ("Head Tracking","Snorricam","Car Grip","Object POV","Car Chasing","Double Dolly"):
        travel={"Head Tracking":.52,"Snorricam":1.3,"Car Grip":2.8,"Object POV":2.6,
                "Car Chasing":2.35,"Double Dolly":-2.05}[name]
        z=travel*p
        if name != "Double Dolly":
            x=(.55 if name=="Car Chasing" else .17)*a*wave
            pan=-math.degrees(math.atan2(x,5.-z))
            y=.055*a*math.sin(tau*3.*u)
            roll={"Head Tracking":.65,"Snorricam":3.4,"Car Grip":1.1,
                  "Object POV":8.,"Car Chasing":2.}[name]*a*math.sin(tau*u)
    elif name in ("FPV Drone","Road Rush","Flying Cam Transition"):
        x=.74*a*math.sin(tau*u)*wave
        y=(.73 if name=="Flying Cam Transition" else .25)*a*math.sin(tau*u)
        z=(6.4 if name=="Flying Cam Transition" else 3.55)*p
        roll=-x*(22. if name=="FPV Drone" else 11.)
        pan=-x*9.
        tilt=5.*y
    elif name=="Robo Arm":
        v=a*_ramp(u,.07,.86)
        x=1.95*v
        y=-1.65*wave*a
        z=1.95*v
        pan=-math.degrees(math.atan2(x,5.-z))
        tilt=math.degrees(math.atan2(y,math.hypot(x,5.-z)))
    elif name in ("Through Object In","Through Object Out","Mouth In","Eyes In"):
        z={"Through Object In":6.25,"Through Object Out":-4.7,"Mouth In":5.4,"Eyes In":3.2}[name]*p
        if name=="Eyes In":
            zoom=1.+1.4*p
    elif name=="Hyperlapse":
        z=3.65*p
        y=-.35*p
    elif name=="BTS":
        z=-3.1*p
        zoom=1.-.23*p
    elif name=="Fisheye":
        zoom=1.-.42*p
    else:
        raise ValueError("Unknown camera preset: "+name)
    return np.array([x,y,z,pan,tilt,roll,math.log(zoom)],dtype=np.float64)

def trajectory(motion_a, strength_a, motion_b, strength_b, timing, frames):
    poses=np.repeat(np.eye(4)[None],frames,axis=0)
    lenses=np.empty(frames)
    for i in range(frames):
        u=_ease(i/(frames-1),timing)
        move=_move(motion_a,u,strength_a)+_move(motion_b,u,strength_b)
        x,y,z,pan,tilt,roll,logzoom=move
        rx,ry,rz=np.deg2rad([tilt,pan,roll])
        sx,sy,sz=np.sin([rx,ry,rz])
        cx,cy,cz=np.cos([rx,ry,rz])
        poses[i,:3,:3]=np.array([[cz,-sz,0],[sz,cz,0],[0,0,1]]) @ np.array(
            [[cy,0,sy],[0,1,0],[-sy,0,cy]]) @ np.array([[1,0,0],[0,cx,-sx],[0,sx,cx]])
        poses[i,:3,3]=x,y,z
        lenses[i]=min(4.,max(.25,math.exp(logzoom)))
    return poses,lenses
