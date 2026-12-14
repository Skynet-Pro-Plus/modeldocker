"""Local camera trajectories and a model-free viewfinder for ComfyUI."""
import json
from pathlib import Path
import torch
from .paths import trajectory, TIMINGS

DIRECTIONS = json.loads(Path(__file__).with_name("directions.json").read_text(encoding="utf-8"))
MOVES = sorted(DIRECTIONS, key=str.casefold)
SIZES = ["512 x 288", "384 x 224", "512 x 512", "288 x 512", "640 x 368", "832 x 480"]
LENGTHS = ["49 frames", "81 frames", "33 frames", "17 frames"]


class CameraStudyRig:
    CATEGORY = "Camera Study"
    RETURN_TYPES = ("CAMERA_STUDY_TRACK", "STRING")
    RETURN_NAMES = ("track", "positive_prompt")
    FUNCTION = "plan"
    DESCRIPTION = "Combines moves in camera coordinates. Strength scales movement. Prompt-based effects respond to text."

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "motion_a": (MOVES, {"default": "Dolly In"}),
            "strength_a": ("FLOAT", {"default": 1., "min": 0., "max": 1., "step": .05}),
            "motion_b": (["Off"] + MOVES, {"default": "Off"}),
            "strength_b": ("FLOAT", {"default": .35, "min": 0., "max": 1., "step": .05}),
            "timing": (TIMINGS,),
            "size": (SIZES,),
            "length": (LENGTHS,),
            "camera_text": ("BOOLEAN", {"default": True, "tooltip": "Append the selected camera direction. Disable to test geometry alone."}),
            "scene": ("STRING", {"multiline": True, "default": "One continuous shot. Natural movement, consistent lighting."})
        }}

    def plan(self, motion_a, strength_a, motion_b, strength_b, timing, size, length, camera_text, scene):
        w,h=map(int,size.split(" x "))
        frames=int(length.split()[0])
        if size not in SIZES or length not in LENGTHS:
            raise ValueError("Choose a listed canvas size and clip length.")
        poses,zooms=trajectory(motion_a,strength_a,motion_b,strength_b,timing,frames)
        parts=[scene.strip()]
        if camera_text:
            active=list(dict.fromkeys(m for m,a in ((motion_a,strength_a),(motion_b,strength_b))
                                      if m!="Off" and a>0))
            for m in active:
                if m in ("General","Static") and len(active)>1:
                    continue
                parts.append(DIRECTIONS[m]["prompt"])
        return ((poses,zooms,w,h)," ".join(s for s in parts if s))


def camera_rays(poses, zooms, w, h):
    """Make Wan's temporally packed Pluecker tensor in small CPU blocks."""
    frames=len(poses)
    if frames%4!=1 or w%16 or h%16:
        raise ValueError("Expected 4k+1 frames and dimensions divisible by 16.")
    # Match Wan's 16:9 intrinsics on a wide frame. On narrow frames choose a
    # square-pixel lens to keep the field of view consistent with the viewfinder.
    fx=.5*max(w,h)
    yy,xx=torch.meshgrid(torch.arange(h,dtype=torch.float32),torch.arange(w,dtype=torch.float32),indexing="ij")
    uv=torch.stack([(xx+.5-w*.5)/fx,(yy+.5-h*.5)/fx],dim=-1).reshape(1,-1,2)
    out=torch.empty((1,24,(frames+3)//4,h,w),dtype=torch.float32)
    for start in range(0,frames,4):
        stop=min(start+4,frames)
        transform=torch.as_tensor(poses[start:stop],dtype=torch.float32)
        lens=torch.as_tensor(zooms[start:stop],dtype=torch.float32).reshape(-1,1,1)
        xy=uv/lens
        ray=torch.cat((xy,torch.ones_like(xy[:,:,:1])),dim=-1)
        ray=ray/torch.linalg.vector_norm(ray,dim=-1,keepdim=True)
        direction=ray @ transform[:,:3,:3].transpose(1,2)
        moment=torch.linalg.cross(transform[:,None,:3,3],direction,dim=-1)
        rays=torch.cat((moment,direction),dim=-1).view(stop-start,h,w,6).permute(0,3,1,2)
        for offset,frame in enumerate(range(start,stop)):
            if frame==0:
                out[0,:,0].view(6,4,h,w).copy_(rays[0,:,None,:,:].expand(-1,4,-1,-1))
            else:
                block,sub=divmod(frame-1,4)
                out[0,sub::4,block+1].copy_(rays[offset])
    return out


class CameraStudyWan:
    CATEGORY="Camera Study"
    FUNCTION="encode"
    RETURN_TYPES=("WAN_CAMERA_EMBEDDING","INT","INT","INT")
    RETURN_NAMES=("camera_embedding","width","height","length")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required":{"track":("CAMERA_STUDY_TRACK",)}}

    def encode(self,track):
        poses,zooms,w,h=track
        return camera_rays(poses,zooms,w,h),w,h,len(poses)


class CameraStudyPreview:
    CATEGORY="Camera Study"
    FUNCTION="preview"
    RETURN_TYPES=("IMAGE",)
    RETURN_NAMES=("frames",)
    DESCRIPTION="Render a small 3D test scene on CPU. Prompt and subject effects are excluded."

    @classmethod
    def INPUT_TYPES(cls):
        return {"required":{"track":("CAMERA_STUDY_TRACK",)}}

    def preview(self,track):
        from .studio import render
        poses,zooms,w,h=track
        scale=min(1.,512/max(w,h))
        width=2*round(w*scale/2)
        height=2*round(h*scale/2)
        return (torch.from_numpy(render(poses,zooms,width,height)),)


NODE_CLASS_MAPPINGS={n.__name__:n for n in (CameraStudyRig,CameraStudyWan,CameraStudyPreview)}
NODE_DISPLAY_NAME_MAPPINGS={"CameraStudyRig":"Camera Study | Shot controls",
                            "CameraStudyWan":"Camera Study | Wan camera path",
                            "CameraStudyPreview":"Camera Study | 3D viewfinder"}
