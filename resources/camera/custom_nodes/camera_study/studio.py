"""A low-poly island for checking a camera track without model weights."""

from math import pi, sin, cos
from random import Random

import numpy as np
from PIL import Image, ImageDraw


def _island():
    rng = Random(711)
    verts, faces, colors, layers = [], [], [], []

    def face(points, color, shade, layer):
        i = len(verts)
        verts.extend((x, -y, z + 5) for x, y, z in points)
        faces.append(range(i, len(verts)))
        colors.append(tuple(min(255, round(v * shade)) for v in color))
        layers.append(layer)

    def shape(x, z, rings, n=10, layer=1, phase=0):
        angles = [2 * pi * (i - .5) / n + phase for i in range(n)]
        for k, (y, r, color) in enumerate(rings):
            points = [(x + r * sin(a), y, z - r * cos(a)) for a in angles]
            if k:
                for j, a in enumerate(angles):
                    b = (j + 1) % n
                    light = .82 + .21 * cos(a + pi/n + .96)
                    face((prev[j], prev[b], points[b], points[j]), color, light, layer)
            else:
                face(points, rings[1][2], .56, layer)
            prev = points
        if r:
            face(points, color, 1.1, layer)

    ink, rust, stone = (38, 51, 76), (225, 75, 50), (87, 98, 123)
    milk, gold, grass = (255, 235, 192), (255, 191, 68), (130, 168, 110)
    # Each ring sets the top height, radius and paint of one frustum.
    shape(0, 0, [(-1.39, 1.91, None), (-1.34, 1.9, (195, 233, 218)),
                 (-1.32, 1.82, ink), (-1.10, 1.72, stone),
                 (-.98, 1.53, (149, 147, 146)), (-.94, 1.51, grass)], 13, 0)
    shape(0, 0, [(-.94, .56, None), (-.81, .54, stone), (-.77, .48, milk),
                 (-.21, .406, milk), (.18, .355, rust), (.60, .30, milk),
                 (.94, .275, rust), (1.02, .42, ink), (1.08, .42, stone),
                 (1.12, .26, ink), (1.44, .26, (255, 213, 104)),
                 (1.48, .36, ink), (1.69, .055, rust), (1.79, .02, gold)], 12)
    for i in range(8):
        a = i * pi / 4
        for r, low, high, w, color in ((.263, 1.12, 1.44, .014, ink),
                                      (.395, 1.08, 1.21, .012, ink),
                                      (.32, .29, .47, .045, ink)):
            if low == .29 and i % 2:
                continue
            def pt(v, h):
                d = (.40 - .126 * h) if low == .29 else r
                return (d * sin(a) + v * cos(a), h, -d * cos(a) + v * sin(a))
            face([pt(-w, low), pt(w, low), pt(w, high), pt(-w, high)], color, 1, 1)
        if i % 2 == 0:
            def door(v, h):
                d = .41 - .13 * (h + .21)
                return d * sin(a) + v * cos(a), h, -d * cos(a) + v * sin(a)
            face([door(-.085, -.78), door(.085, -.78), door(.085, -.42),
                  door(-.085, -.42)], ink, 1, 1)
    shape(0, 0, [(1.20, .406, None), (1.223, .406, ink)], 12)
    for x, z, h in [(-1.23, .02, .75), (-.94, .40, 1.11), (-.83, -.58, .54),
                    (.93, .57, 1.04), (1.22, .17, .73), (.9, -.63, .46),
                    (.18, 1.09, .68), (-.45, 1.10, .83)]:
        shape(x, z, [(-.94, .042, None), (-.68, .035, ink)], 5)
        for k, paint in enumerate([(19, 85, 91), (26, 117, 110), (59, 151, 122)]):
            y = -.94 + (.14 + k * .21) * h
            shape(x, z, [(y, (.28 - k * .054) * h, None),
                         (y + .46 * h, 0, paint)], 7)
    for i in range(29):
        a = 2 * pi * i / 29
        r = rng.uniform(1.6, 2.18)
        s = rng.uniform(.085, .265)
        shape(r * sin(a), r * cos(a), [(-1.35, s, None), (-1.35 + .61*s, .75*s, stone),
                                       (-1.35 + s, .43*s, (156, 151, 144))], 5, 1, a)
    for x, z in [(-2.45, -1.81), (2.26, -2.20), (3.16, .80),
                 (-2.95, 1.62), (1.7, 2.74), (-.68, 3.16)]:
        shape(x, z, [(-1.35, .125, None), (-1.29, .16, ink), (-1.20, .147, rust),
                     (-1.11, .075, milk), (-.94, .051, rust), (-.9, .026, gold)], 8)
    for x, z in [(-3.48, 1.55), (4.5, 2.60), (.85, -6.02), (-4.65, -2.73)]:
        shape(x, z, [(-1.35, .25, None), (-1.19, .40, ink)], 6)
        face([(x, -.09, z), (x, -1.17, z), (x - .49, -1.17, z)], milk, 1, 1)
        face([(x+.04, -.33, z), (x+.04, -1.17, z), (x + .37, -1.17, z)], gold, 1, 1)
    verts = np.array(verts, np.float32)
    starts = np.array([f.start for f in faces])
    lengths = np.array([len(f) for f in faces])
    centers = np.add.reduceat(verts, starts, axis=0) / lengths[:, None]
    return verts, centers, starts, lengths, colors, np.asarray(layers)


def _sky(dx, dy, dz, height, width, origin):
    # Sky and mountain ridges are fixed in world space. The water is a plane.
    horizon = np.hypot(dx, dz)
    alt = -dy / np.maximum(horizon, .0001)
    angle = np.arctan2(dx, dz)
    fade = np.clip(alt * 1.46, 0, 1)[..., None]
    pixels = (1 - fade) * np.array([255, 206, 157], 'f') + fade * np.array([67, 139, 195], 'f')
    sun = (angle + .56)**2 + (alt - .29)**2
    pixels += np.exp(-14 * sun)[..., None] * np.array([40, 32, 18], 'f')
    pixels[sun < .0083] = (255, 249, 204)
    for j, color in enumerate([(165, 151, 166), (103, 124, 154), (64, 92, 126)]):
        a = angle + j * 2
        b = .11 + .07*np.sin(6*a) + .04*np.abs(np.sin(19*a)) + .02*np.sin(37*a)
        pixels[alt < (.85 - j*.21)*b - j*.021] = color
    ocean = dy > 0
    t = (1.35 - origin[1]) / np.maximum(dy[ocean], .0001)
    x, z = origin[0]+dx[ocean]*t, origin[2]+dz[ocean]*t
    shimmer = np.sin(x*2 + 2*np.sin(6*z)) + np.sin(17*z + .5*x) + np.cos(32*z - x)
    glint = np.exp(-15 * (angle[ocean] + .56)**2)
    depth = np.clip(1 - 5 / np.maximum(5, t), 0, 1)
    blue = np.array([16, 121, 145], 'f') + depth[:, None] * np.array([75, 54, 45], 'f')
    blue += (np.maximum(shimmer-1.15, 0) * np.clip((22-t)/8, 0, 1))[:, None] * 29
    pixels[ocean] = blue + (glint * (1 + .31*shimmer))[:, None] * np.array([105, 44, 10], 'f')
    return Image.fromarray(np.uint8(np.clip(pixels, 0, 255))).resize((2*width, 2*height), Image.Resampling.BILINEAR)


def render(poses, zooms, width, height):
    verts, centers, start, size, colors, layer = _island()
    result = np.empty((len(poses), height, width, 3), np.float32)
    ys, xs = np.mgrid[0:height, 0:width].astype('f')
    screen = np.stack([xs+.5-width/2, ys+.5-height/2, np.ones_like(xs)], -1)
    for frame, (pose, zoom) in enumerate(zip(poses, zooms)):
        rot, origin = pose[:3, :3].astype('f'), pose[:3, 3].astype('f')
        focal = max(width, height) * .5 * zoom
        rays = screen.copy()
        rays[..., :2] /= focal
        sky = _sky(*(rays @ rot.T).transpose(2, 0, 1), height, width, origin)
        draw = ImageDraw.Draw(sky)
        camera = (verts - origin) @ rot
        z = camera[:, 2]
        xy = camera[:, :2] * (2*focal / np.maximum(z, .01))[:, None] + (width, height)
        inside = np.minimum.reduceat(z, start) > .01
        for k, edge in enumerate((width, height)):
            inside &= np.maximum.reduceat(xy[:, k], start) >= 0
            inside &= np.minimum.reduceat(xy[:, k], start) <= 2*edge
        depth = ((centers - origin)**2).sum(1)
        points = np.rint(xy).astype(int).ravel().tolist()
        order = np.lexsort((-depth, layer))
        for i in order[inside[order]]:
            offset = start[i] * 2
            draw.polygon(points[offset:offset+size[i]*2], fill=colors[i])
        image = sky.resize((width, height), Image.Resampling.LANCZOS)
        result[frame] = np.asarray(image, np.float32) / 255
    return result
