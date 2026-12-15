"""Compare rendered stickers, independent of compression and container metadata."""
from dataclasses import dataclass
import io
import struct
import zlib
from PIL import Image, ImageChops, ImageOps, ImageSequence

SIZE = 64
FRAME_SIZE = SIZE * SIZE * 4
HEADER = struct.Struct("<III")
MAX_FRAMES = 1500


@dataclass
class Signature:
    width: int
    height: int
    frames: list
    coarse: bytes

    def pack(self):
        raw = b"".join(f.tobytes() for f in self.frames)
        return HEADER.pack(self.width, self.height, len(self.frames)) + zlib.compress(raw, 2)

    @classmethod
    def unpack(cls, data):
        width, height, count = HEADER.unpack_from(data)
        if not (width and height and 1 <= count <= MAX_FRAMES):
            raise ValueError("Invalid cache dimensions")
        stream = zlib.decompressobj()
        raw = stream.decompress(data[HEADER.size:], count * FRAME_SIZE + 1)
        if not stream.eof or len(raw) != count * FRAME_SIZE:
            raise ValueError("Invalid cached frames")
        frames = [Image.frombytes("CMYK", (SIZE, SIZE), raw[i:i+FRAME_SIZE])
                  for i in range(0, len(raw), FRAME_SIZE)]
        return cls(width, height, frames, on_white(frames[0]).reduce(16).tobytes())


def fingerprint(raw):
    """Premultiply transparency. Use four independent byte planes, without color conversion."""
    with Image.open(io.BytesIO(raw)) as im:
        if im.format not in {"GIF", "PNG", "JPEG", "WEBP", "BMP"}:
            return None
        frames = []
        last = None
        for i, frame in enumerate(ImageSequence.Iterator(im)):
            if i >= MAX_FRAMES or im.width * im.height * (i+1) > 150_000_000:
                return None
            oriented = ImageOps.exif_transpose(frame)
            w, h = oriented.size
            rgba = oriented.convert("RGBA").resize((SIZE, SIZE), Image.Resampling.LANCZOS)
            # CMYK here is only a four-channel storage type. It avoids Pillow
            # ignoring RGB differences on frames whose alpha is identical.
            pixels = rgba.convert("RGBa").tobytes()
            if last != pixels:
                frames.append(Image.frombytes("CMYK", (SIZE, SIZE), pixels))
                last = pixels
        if frames:
            return Signature(w, h, frames, on_white(frames[0]).reduce(16).tobytes())


def on_white(frame):
    r, g, b, alpha = frame.split()
    white = ImageChops.invert(alpha)
    return Image.merge("RGB",tuple(ImageChops.add(x,white) for x in (r,g,b)))


def frame_matches(a, b):
    # Some encoders flatten a transparent sticker on white. Keep the alpha
    # test when both files have transparency, and never match an empty frame.
    x, y = a.getextrema()[3], b.getextrema()[3]
    if (x[0] == 255) != (y[0] == 255):
        if min(x[1], y[1]) < 200:
            return False
        a, b = on_white(a), on_white(b)
        if max(mx-mn for mn,mx in a.getextrema())<12:
            return False
    if a == b:
        return True
    if all(mx-mn < 8 for mn,mx in a.getextrema()+b.getextrema()):
        return False
    diff = ImageChops.difference(a, b)
    extrema = diff.getextrema()
    if max(m for _, m in extrema) <= 2:
        return True
    # Small captions and reaction marks can change without materially affecting
    # a global hash. Reject concentrated differences even on a uniform base.
    peaks = [mx for mn, mx in diff.reduce(4).getextrema()]
    if max(peaks[:3]) > 40 or (len(peaks)==4 and peaks[3] > 36):
        return False
    hist = diff.histogram()
    n = SIZE * SIZE
    for start in range(0,len(hist),256):
        counts = hist[start:start+256]
        if sum(i*c for i,c in enumerate(counts)) > n * (3 if start==768 else 5.5):
            return False
        if sum(counts[48:]) > n * .009:
            return False
    return True


def same_picture(a, b):
    if not a or not b:
        return False
    if (len(a.frames)==1) != (len(b.frames)==1):
        return False
    x, y = a.width * b.height, b.width * a.height
    if max(x,y) > 1.025 * min(x,y):
        return False
    if sum(abs(x-y) for x,y in zip(a.coarse,b.coarse)) > len(a.coarse)*6:
        return False
    left, right = a.frames, b.frames
    if len(left)==len(right):
        return all(frame_matches(x,y) for x,y in zip(left,right))
    # Permit merged duplicate frames only if the full sequence of both
    # animations is covered in order. Never decide from the poster frame.
    if abs(len(left)-len(right)) > max(2, min(len(left),len(right))//5):
        return False
    prior = set()
    for i,frame in enumerate(left):
        aligned = round(i*(len(right)-1)/(len(left)-1))
        now = set()
        for j in range(max(0,aligned-2), min(len(right),aligned+3)):
            if ((i==j==0 or j in prior or j-1 in prior or j-1 in now)
                    and frame_matches(frame,right[j])):
                now.add(j)
        if not now:
            return False
        prior = now
    return len(right)-1 in prior

