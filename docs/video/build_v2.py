import json, re, subprocess, pathlib
from PIL import Image, ImageDraw, ImageFilter, ImageFont

BASE = pathlib.Path('/tmp/v2')
REPO = pathlib.Path('/Users/a1-6/AI Shared/repo/spark-monitor/docs/video')
DURS = [9.54, 8.29, 11.65, 8.46, 11.18, 6.81, 11.22, 7.43]
assert abs(sum(DURS) - 74.58) < 0.01

# ---------- 1) 分镜 → 无声视频 ----------
lst = BASE / 'frames.txt'
lines = []
t0 = 0.0
for i, d in enumerate(DURS, 1):
    lines.append(f"file '{BASE}/frames/s{i}.png'")
    lines.append(f"duration {d:.2f}")
lst.write_text('\n'.join(lines) + '\n', encoding='utf-8')

subprocess.run(['ffmpeg','-y','-f','concat','-safe','0','-i',str(lst),
                '-r','30','-c:v','libx264','-preset','veryfast','-crf','18',
                '-pix_fmt','yuv420p','-t','74.58', str(BASE/'silent.mp4')], check=True)
print('silent ok')

# ---------- 2) 字幕条带 ----------
srt = (REPO/'subs.srt').read_text(encoding='utf-8')
blocks = [b for b in re.split(r'\n\s*\n', srt.strip()) if b.strip()]
cues = []
for b in blocks:
    ls = [x for x in b.splitlines() if x.strip()]
    if len(ls) < 3: continue
    m = re.match(r'(\d+):(\d+):(\d+),(\d+)\s*-->\s*(\d+):(\d+):(\d+),(\d+)', ls[1])
    if not m: continue
    g = list(map(int, m.groups()))
    st = g[0]*3600 + g[1]*60 + g[2] + g[3]/1000
    en = g[4]*3600 + g[5]*60 + g[6] + g[7]/1000
    cues.append({'start': st, 'end': en, 'text': ' '.join(ls[2:])})
print('cues', len(cues))

BAND_TOP, BAND_H = 840, 240
FONT = '/System/Library/Fonts/Hiragino Sans GB.ttc'
SIZE, GAP, OUTLINE, MARGIN = 46, 16, 3, 64
subs = BASE/'subs'; subs.mkdir(exist_ok=True)

def render(idx, text):
    lines = text.split('|')
    font = ImageFont.truetype(FONT, SIZE, index=0)
    band = Image.new('RGBA', (1920, BAND_H), (0,0,0,0))
    d = ImageDraw.Draw(band)
    heights = []
    for ln in lines:
        bb = d.textbbox((0,0), ln, font=font, stroke_width=OUTLINE)
        heights.append((ln, bb[2]-bb[0], bb[3]-bb[1]))
    total = sum(h for _,_,h in heights) + GAP*(len(lines)-1)
    y = BAND_H - MARGIN - total
    shadow = Image.new('RGBA', band.size, (0,0,0,0))
    sd = ImageDraw.Draw(shadow)
    for ln, w, h in heights:
        x = (1920 - w)//2
        sd.text((x, y+4), ln, font=font, fill=(0,0,0,165), stroke_width=OUTLINE, stroke_fill=(0,0,0,165))
        y += h + GAP
    band = Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(5)), band)
    d = ImageDraw.Draw(band)
    y = BAND_H - MARGIN - total
    for ln, w, h in heights:
        x = (1920 - w)//2
        d.text((x, y), ln, font=font, fill=(255,255,255,255), stroke_width=OUTLINE, stroke_fill=(10,4,16,240))
        y += h + GAP
    band.save(subs/f'sub{idx:02d}.png')

for i, c in enumerate(cues, 1):
    render(i, c['text'])

# ---------- 3) 合成（只在底部 240px 条带叠加）+ 音轨 ----------
cmd = ['ffmpeg','-y','-v','error','-i',str(BASE/'silent.mp4'),'-i',str(BASE/'voice.wav')]
for i in range(1, len(cues)+1):
    cmd += ['-loop','1','-framerate','30','-i', str(subs/f'sub{i:02d}.png')]
parts = ["[0:v]crop=1920:840:0:0[top]", "[0:v]crop=1920:240:0:840[bot0]"]
prev = 'bot0'
for i, c in enumerate(cues, 1):
    parts.append("[%s][%d:v]overlay=0:0:enable='between(t,%.2f,%.2f)'[b%d]" % (prev, i+1, c['start'], c['end'], i))
    prev = f'b{i}'
parts.append(f"[top][{prev}]vstack=inputs=2[v]")
cmd += ['-filter_complex',';'.join(parts),'-map','[v]','-map','1:a',
        '-c:v','libx264','-preset','veryfast','-crf','19','-profile:v','high','-level','4.1',
        '-pix_fmt','yuv420p','-r','30','-c:a','aac','-b:a','160k','-t','74.60','-movflags','+faststart',
        str(BASE/'final_v2.mp4')]
subprocess.run(cmd, check=True)
print('final_v2 ok')
