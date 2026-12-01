# montage of shots (desk 1024x642, phone 390x844 at 1x) -> explore/sheet_<n>.png
import sys, json, os
from PIL import Image, ImageDraw
ids = sys.argv[2:]; out = sys.argv[1]
tiles = []
for i in ids:
    im = Image.open(f"shots/{i}.png").convert("RGB")
    w, h = (390, 844) if i.endswith("_phone") else (1024, 642)
    im = im.resize((w, h), Image.LANCZOS); d = ImageDraw.Draw(im)
    rf = f"shots/{i}.rects.json"
    if os.path.exists(rf):
        for k, r in json.load(open(rf)).items():
            d.rectangle([r[0], r[1], r[0] + r[2], r[1] + r[3]], outline=(230, 120, 0), width=2); d.text((r[0] + 4, r[1] + 2), k, fill=(230, 0, 0))
    d.rectangle([0, 0, 160, 16], fill=(0, 0, 0)); d.text((4, 2), i, fill=(255, 255, 255)); tiles.append(im)
W = sum(t.width for t in tiles) + 10 * len(tiles); H = max(t.height for t in tiles)
S = Image.new("RGB", (W, H), "white"); x = 0
for t in tiles: S.paste(t, (x, 0)); x += t.width + 10
S.save(out); print(out, S.size)
