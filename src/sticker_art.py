"""Original artwork for Distorted Face (U+1FAEA) and a penguin chick."""
from functools import lru_cache
from PIL import Image, ImageDraw


@lru_cache(maxsize=12)
def distorted_face(size):
    """Paint the same expression for the app, taskbar and window at any DPI."""
    s=4
    im=Image.new("RGBA",(160*s,160*s))
    d=ImageDraw.Draw(im)
    d.ellipse((2*s,4*s,158*s,156*s),fill="#e38c18")
    for i in range(156*s):
        y=i/s
        r=1-((y-79)/74)**2
        if r<=0:continue
        dx=76*r**.5
        t=abs((y-69)/88)**1.7
        d.line((round((80-dx)*s),i,round((80+dx)*s),i),
               fill=(255,round(230-62*t),round(71-55*t)))
    mask=im.getchannel("A")
    for direction in (-1,1):
        eye=Image.new("RGBA",(70*s,82*s))
        e=ImageDraw.Draw(eye)
        e.ellipse((4*s,4*s,66*s,78*s),fill="#fffdf9")
        x=(35+direction*6)*s
        e.ellipse((x-13*s,22*s,x+13*s,55*s),fill="#392410")
        if size>=32:
            e.ellipse((x-6*s,26*s,x,33*s),fill="#89673f")
        eye=eye.rotate(direction*20,Image.Resampling.BICUBIC)
        im.alpha_composite(eye,((45+direction*51)*s,22*s))
    im.putalpha(mask)
    d.rounded_rectangle((56*s,126*s,104*s,139*s),radius=6*s,fill="#412603")
    return im.resize((size,size),Image.Resampling.LANCZOS)


def penguin(draw, color):
    """Front view with a round hood, a heart-shaped facial disc and short flippers."""
    def path(start,*segments,width=5):
        pts=[start]
        for a,b,c in segments:
            for i in range(1,25):
                t=i/24
                u=1-t
                pts.append(tuple(round(u**3*p+3*u*u*t*q+3*u*t*t*r+t**3*v)
                                 for p,q,r,v in zip(start,a,b,c)))
            start=c
        draw.line(pts,fill=color,width=width,joint="curve")
        for x,y in (pts[0],pts[-1]):
            h=width//2
            draw.ellipse((x-h,y-h,x+h,y+h),fill=color)
    for side in (-1,1):
        def half(*points,width=5):
            p=[(80+x*side,y) for x,y in points]
            path(p[0],*(p[i:i+3] for i in range(1,len(p),3)),width=width)
        half((0,25),(25,25),(37,43),(34,67),(34,74),(48,85),(49,101),
             (49,108),(41,105),(33,96))
        half((0,127),(27,127),(36,118),(32,90))
        half((0,51),(10,37),(27,45),(26,61),(26,75),(16,81),(0,81))
        half((12,126),(13,132),(20,133),(25,131))
        x=80+side*13
        draw.ellipse((x-4,55,x+4,64),fill=color)
    draw.polygon([(72,66),(80,63),(88,66),(80,73)],fill=color)
