#!/usr/bin/env python3
"""建立剪輯工作區，檢查素材並保留原片。"""
import argparse
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess
import sys

FOLDERS = ('01_原片', '02_補充素材', '03_工程', '04_字幕', '05_預覽', '06_成片')


def create(root, episode):
    if not episode.strip() or episode in ('.', '..') or any(x in episode for x in '/\\\r\n\t'):
        raise ValueError('期名須為單個有效目錄名')
    base = root.resolve()
    legacy = {'02_補充素材': '02_\u8865充素材', '05_預覽': '05_\u9884\u89c8',
              '剪輯表.csv': '剪\u8f91表.csv', '素材來源.csv': '素材\u6765\u6e90.csv', '驗收.csv': '\u9a8c收.csv'}

    def existing(parent, name):
        if name in legacy and not (parent / name).exists() and (parent / legacy[name]).exists():
            return legacy[name]
        return name

    paths = [base / existing(base, name) / episode for name in FOLDERS]
    for p in paths:
        if p.parent.is_symlink() or p.is_symlink() or (p.exists() and not p.is_dir()):
            raise ValueError(f'需先核對路徑 {p}')
    for p in paths:
        p.mkdir(parents=True, exist_ok=True)
    tables = {
        '剪輯表.csv': ['段落', '源檔案', '原片入秒', '原片出秒_不含', '說話方', '左偏移幀', '右偏移幀', '繁中原意', '畫面', '核對狀態'],
        '素材來源.csv': ['素材ID','成片入點','成片出點','口播主張','發佈者','原文連結或檔案','頁碼或源時碼','發佈日期','數據截至','單位及口徑','本地素材','署名與使用條件','核對狀態'],
        '驗收.csv': ['版本與路徑','畫幅','幀率','成片秒數','檢查位置','畫面','字幕','口型與聲音','來源','結果及待處理'],
    }
    tables = {existing(paths[2], k): v for k, v in tables.items()}
    for name, header in tables.items():
        target = paths[2] / name
        if target.is_symlink():
            raise ValueError(f'拒絕寫入連結 {target}')
        if not target.exists():
            with target.open('x', encoding='utf-8-sig', newline='') as out:
                csv.writer(out).writerow(header)
    return {'directories': [str(p) for p in paths], 'tables': list(tables)}


def read_info(path):
    path = path.resolve(strict=True)
    raw = subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-show_format',
                                   '-of', 'json', str(path)])
    obj = json.loads(raw)
    keep = ('codec_type', 'codec_name', 'width', 'height', 'r_frame_rate', 'avg_frame_rate',
            'start_time', 'duration', 'nb_frames', 'sample_rate', 'channels', 'pix_fmt')
    return {'file': str(path), 'duration': obj.get('format', {}).get('duration'),
            'streams': [{k: s[k] for k in keep if k in s} for s in obj['streams']
                        if s['codec_type'] in ('audio', 'video') and not s.get('disposition', {}).get('attached_pic')]}


def aac_digest(path):
    h = hashlib.sha256()
    with subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(path.resolve()),
                           '-map', '0:a:0', '-c:a', 'copy', '-f', 'adts', '-'], stdout=subprocess.PIPE) as task:
        for chunk in iter(lambda: task.stdout.read(1024 * 1024), b''):
            h.update(chunk)
        if task.wait():
            raise ValueError('無法讀取 AAC 音軌')
    return h.digest()


def check(opts):
    info = read_info(opts.file)
    video = next((r for r in info['streams'] if r['codec_type'] == 'video'), None)
    audio = next((r for r in info['streams'] if r['codec_type'] == 'audio'), None)
    if not video or not audio:
        raise ValueError('缺少節目畫面或聲音')
    fps = Fraction(video['avg_frame_rate'])
    if fps <= 0:
        raise ValueError('無有效幀率')
    if opts.fps is not None and fps != opts.fps:
        raise ValueError(f'幀率不符，實際為 {fps}')
    if opts.size and opts.size != f"{video['width']}x{video['height']}":
        raise ValueError('匯出尺寸不符')
    if opts.frames is not None and int(video.get('nb_frames', -1)) != opts.frames:
        raise ValueError('幀數缺失或不符，核對時間線')
    starts = [float(s['start_time']) for s in (video, audio)]
    ends = [starts[i] + float(s['duration']) for i, s in enumerate((video, audio))]
    if max(abs(starts[0] - starts[1]), abs(ends[0] - ends[1])) > 1 / float(fps) + .001:
        raise ValueError('音畫開始或結束時間相差超過一幀')
    subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',info['file'],
                    '-map','0:V:0','-map','0:a:0','-f','null','-'],check=True)
    info['full_decode'] = 'ok'
    if opts.same_aac:
        if audio['codec_name'] != 'aac' or aac_digest(opts.file) != aac_digest(opts.same_aac):
            raise ValueError('AAC 編碼數據不同，請核對音軌。重新編碼也可能導致差異')
        info['aac_payload_equal'] = True
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='command', required=True)
    new = modes.add_parser('new', help='僅補建目錄和空白表，已有檔案保留')
    new.add_argument('root', type=Path, help='cut 根目錄')
    new.add_argument('episode')
    probe = modes.add_parser('probe', help='快速檢查原片流信息')
    probe.add_argument('files', type=Path, nargs='+')
    qa = modes.add_parser('check', help='全片解碼與音畫軌邊界檢查，不能判斷嘴形')
    qa.add_argument('file', type=Path)
    qa.add_argument('--size', help='1920x1080 或 1080x1920 等')
    qa.add_argument('--fps', type=Fraction)
    qa.add_argument('--frames', type=int)
    qa.add_argument('--same-aac', type=Path, help='預期重用 AAC 音軌時給出對照 MP4')
    args = parser.parse_args()
    if args.command == 'new':
        result = create(args.root, args.episode)
    elif args.command == 'probe':
        result = [read_info(f) for f in args.files]
    else:
        result = check(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (KeyError, ValueError, OSError, subprocess.CalledProcessError, ZeroDivisionError) as exc:
        sys.exit(f'檢查失敗，{exc}')
