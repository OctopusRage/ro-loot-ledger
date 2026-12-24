"""Draw the app icon (assets/icon.png + assets/icon.ico). Pure Pillow, no external art."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
S = 1024

def lerp(a, b, t): return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))

def radial(size, inner, outer, center=(0.5, 0.5)):
    im = Image.new('RGBA', (size, size))
    px = im.load()
    cx, cy = center[0] * size, center[1] * size
    for y in range(size):
        for x in range(size):
            t = min(1.0, ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 / (size * 0.5))
            px[x, y] = lerp(inner, outer, t)
    return im

def font(px):
    for name in ('DejaVuSans-Bold.ttf', 'arialbd.ttf', 'Arial Bold.ttf'):
        try: return ImageFont.truetype(name, px)
        except OSError: pass
    return ImageFont.load_default()

img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
# tile: rounded square, deep purple -> navy
tile = Image.new('RGBA', (S, S))
td = ImageDraw.Draw(tile)
for y in range(S):
    td.line([(0, y), (S, y)], fill=lerp((88, 28, 135, 255), (17, 24, 64, 255), y / S))
mask = Image.new('L', (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([24, 24, S - 24, S - 24], radius=200, fill=255)
img.paste(tile, (0, 0), mask)

# coin shadow
sh = Image.new('RGBA', (S, S), (0, 0, 0, 0))
ImageDraw.Draw(sh).ellipse([210, 250, 830, 870], fill=(0, 0, 0, 140))
img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(30)))

# coin: rim + face with radial gold gradient
coin_box = [190, 200, 810, 820]
rim = radial(S, (255, 214, 102, 255), (180, 110, 20, 255), (0.42, 0.40))
m = Image.new('L', (S, S), 0); ImageDraw.Draw(m).ellipse(coin_box, fill=255)
img.paste(rim, (0, 0), m)
face = radial(S, (255, 236, 150, 255), (214, 150, 40, 255), (0.40, 0.38))
m2 = Image.new('L', (S, S), 0); ImageDraw.Draw(m2).ellipse([250, 260, 750, 760], fill=255)
img.paste(face, (0, 0), m2)
d = ImageDraw.Draw(img)
d.ellipse([250, 260, 750, 760], outline=(150, 90, 10, 255), width=10)

# 'z' for zeny, embossed
f = font(400)
d.text((506, 520), 'z', font=f, fill=(140, 80, 5, 255), anchor='mm')
d.text((500, 510), 'z', font=f, fill=(255, 248, 210, 255), anchor='mm')
# shine
gl = Image.new('RGBA', (S, S), (0, 0, 0, 0))
ImageDraw.Draw(gl).ellipse([300, 290, 520, 420], fill=(255, 255, 255, 90))
img.alpha_composite(gl.filter(ImageFilter.GaussianBlur(25)))

# green profit arrow, bottom-right
d = ImageDraw.Draw(img)
d.ellipse([610, 610, 930, 930], fill=(17, 24, 64, 255))
d.ellipse([630, 630, 910, 910], fill=(22, 163, 74, 255))
d.polygon([(770, 668), (868, 780), (805, 780), (805, 872), (735, 872), (735, 780), (672, 780)],
          fill=(255, 255, 255, 255))

out = ROOT / 'assets'; out.mkdir(exist_ok=True)
icon = img.resize((256, 256), Image.LANCZOS)
icon.save(out / 'icon.png')
img.resize((512, 512), Image.LANCZOS).save(out / 'icon-512.png')
icon.save(out / 'icon.ico', sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print('wrote', out / 'icon.png', out / 'icon.ico')
