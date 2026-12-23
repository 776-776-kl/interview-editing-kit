#!/usr/bin/env python3
"""檢查橫向 SRT 字幕，按需要產生 1080p 字幕圖層。"""
import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import re
import sys

from PIL import Image, ImageDraw, ImageFont

FONT_PATH = Path(__file__).resolve().parents[1] / 'assets' / 'NotoSansCJKtc-Bold.otf'
FONT = ImageFont.truetype(str(FONT_PATH), 80)


def time_ms(value):
    m = re.fullmatch(r'(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})', value.strip())
    if not m:
        raise ValueError(f'無效時碼 {value}')
    h, mi, s, ms = map(int, m.groups())
    return ((h*60 + mi)*60 + s)*1000 + ms


def load_srt(path, fps, total):
    if fps <= 0:
        raise ValueError('幀率必須大於零')
    text = path.read_text(encoding='utf-8-sig').strip()
    if not text:
        raise ValueError('字幕為空')
    last = 0
    for index, block in enumerate(re.split(r'\n[ \t]*\n+', text), 1):
        lines = block.strip().splitlines()
        if len(lines) != 3 or not lines[0].isdigit() or lines[1].count('-->') != 1:
            raise ValueError(f'第 {index} 條需要編號、起止時碼、單行正文。請核對斷句')
        a, b = [time_ms(t) for t in lines[1].split('-->')]
        start, stop = [round(ms * fps / 1000) for ms in (a,b)]
        if a < last or stop <= start or (total is not None and stop > total):
            raise ValueError(f'第 {index} 條重疊、過短或超出成片')
        last = b
        line = lines[2].strip()
        if not line or '|' in line or re.search(r'\*[^*]+\*|<[^>]+>', line):
            raise ValueError(f'第 {index} 條含未處理的排版標記或為空')
        left, top, right, bottom = FONT.getbbox(line, anchor='ms', stroke_width=7)
        extent = max(-left, right)
        if extent > 864 or top < -98 or bottom > 46:
            raise ValueError(f'第 {index} 條超出安全區，按原聲另行斷句。{line}')
        width = 4 * math.ceil((extent + 15)/2)
        yield start, stop, line, width


def render(line, width):
    image = Image.new('RGBA', (width, 144))
    ImageDraw.Draw(image).text((width//2,98),line,font=FONT,anchor='ms',
                                fill='#FFFFFF',stroke_width=7,stroke_fill='#000000')
    return image


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('srt', type=Path)
    p.add_argument('--fps', required=True, type=Fraction, help='例如 25 或 30000/1001')
    p.add_argument('--frames', type=int, help='成片總幀數')
    p.add_argument('--out', type=Path, help='可選，新建字幕層目錄。預設只檢查檔案')
    args = p.parse_args()
    cues = list(load_srt(args.srt, args.fps, args.frames))
    if args.srt.name == 'review.srt':
        edl = args.srt.with_name('edl.json')
        if edl.exists():
            pending = [v['cue'] for v in json.loads(edl.read_text(encoding='utf-8'))['review']]
            if pending:
                print('注意，選段表標記這些字幕跨剪點，請重聽原聲並核對已審稿', pending)
    if args.out:
        folder = args.out
        if not folder.name or re.search(r'\s', folder.name):
            p.error('字幕目錄名須為不帶空白的單個名稱，供 compose 解析')
        folder.mkdir(exist_ok=False, parents=True)
        events = []
        for i, (a,b,line,width) in enumerate(cues,1):
            target = folder / f'{i:05d}.rgba'
            target.write_bytes(render(line, width).tobytes())
            events.append(f'P {a} {b} {960-width//2} 900 {width} 144 256 {folder.name}/{target.name}')
        (folder/'events').write_text('\n'.join(events)+'\n',encoding='utf-8')
    print(f'{len(cues)} 條字幕時序和版面通過，未核聽內容。最寬正文 {max(FONT.getlength(c[2]) for c in cues):.1f} px，末條出點幀 {cues[-1][1]}（不含）')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        sys.exit(f'字幕檢查失敗，{exc}')
