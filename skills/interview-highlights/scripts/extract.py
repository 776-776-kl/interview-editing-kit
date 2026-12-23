#!/usr/bin/env python3
"""把正片時段換算成原片幀數，可另行輸出 PCM 試聽音訊。"""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys
import re
import wave


def parse_time(value):
    if re.fullmatch(r'[0-9]+(?:[.][0-9]+)?',value):
        return Fraction(value)
    if re.fullmatch(r'(?:[0-9]+:[0-5][0-9]|[0-9]+):[0-5][0-9](?:[.][0-9]+)?',value):
        result = Fraction(0)
        for unit in value.split(':'):
            result = result*60 + Fraction(unit)
        return result
    raise argparse.ArgumentTypeError('請使用總秒數、MM:SS.sss 或 HH:MM:SS.sss')


def clock(frame, rate):
    seconds, milliseconds = divmod(round(frame*1000/rate), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}'


def integer(v):
    return type(v) is int


def read_master(path):
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data,list) or not data:
        raise ValueError('需要全片時間線數組，如 build/v3/full.json')
    cursor = 0
    for k,row in enumerate(data):
        if not all(integer(row[field]) for field in ('time','src','n')):
            raise ValueError(f'第 {k+1} 段必須用整數幀')
        if row['time'] != cursor or row['n'] < 1:
            raise ValueError(f'第 {k+1} 段出入點不連續。請核對全片 time')
        if row['src']>=0:
            if len(row['shift']) != 2 or not all(integer(v) for v in row['shift']):
                raise ValueError(f'第 {k+1} 段需給出兩個整數偏移量')
            if row['src']+min(row['shift'])<0:
                raise ValueError(f'第 {k+1} 段偏移越過原片開頭')
        last=0
        for a,b,s in row.get('ss',[]):
            if not (integer(a) and integer(b) and last<=a<b<=row['n'] and isinstance(s,str)):
                raise ValueError(f'第 {k+1} 段的字幕需用段內相對幀且不重疊')
            last=b
        cursor+=row['n']
    return data, cursor


def plan(data,total,ranges,rate):
    if rate<=0:
        raise ValueError('幀率必須為正數')
    out={'fps':str(rate), 'frames':0, 'ranges':[], 'clips':[], 'cues':[], 'review':[]}
    for idx,(start,end) in enumerate(ranges,1):
        if not 0 <= start < end:
            raise ValueError(f'選段 {idx} 起止時間有誤')
        a,b = round(start*rate),round(end*rate)
        if not 0<=a<b<=total:
            raise ValueError(f'選段 {idx} 在量化後為空或超出全片')
        pos=out['frames']
        out['ranges'].append({'time':pos,'master':a,'n':b-a})
        for row in data:
            t=row['time']
            first,last=max(a,t),min(b,t+row['n'])
            if first>=last:
                continue
            if row['src']<0:
                raise ValueError(f'選段 {idx} 包含生成畫面 {row.get("key",t)}。請拆開取人聲段，另行安排圖版')
            clip={'time':pos+first-a, 'master':first, 'src':row['src']+first-t,
                  'n':last-first,'shift':row['shift'],'side':row.get('side','B')}
            out['clips'].append(clip)
            for left,right,text in row.get('ss',[]):
                u,v=max(first,t+left),min(last,t+right)
                if u>=v:
                    continue
                if u!=t+left or v!=t+right:
                    out['review'].append({'cue':len(out['cues'])+1,'range':idx,
                                          'original_master_span':[t+left,t+right]})
                out['cues'].append([pos+u-a,pos+v-a,text])
        out['frames']+=b-a
    return out


def save_audio(src,out,rate,total,folder):
    # 按正片的絕對時間及累計輸出幀數換算取樣邊界。
    with wave.open(str(src),'rb') as reader:
        hz=reader.getframerate()
        sample=lambda f:round(f*hz/rate)
        if abs(reader.getnframes()-sample(total))>1:
            raise ValueError('WAV 長度與全片幀數不符。核對版本、幀率及是否含片尾')
        unit=reader.getnchannels()*reader.getsampwidth()
        if folder is None:
            return
        with wave.open(str(folder/'review.wav'),'wb') as writer:
            writer.setparams(reader.getparams())
            for cut in out['ranges']:
                count=sample(cut['time']+cut['n'])-sample(cut['time'])
                reader.setpos(sample(cut['master']))
                while count:
                    size=min(hz*10,count)
                    block=reader.readframes(size)
                    # 非整數幀率可能令最後一個取樣點超出原片末幀。
                    if len(block)==(size-1)*unit and size==count and block:
                        block+=block[-unit:]
                    if len(block)!=size*unit:
                        raise ValueError('原聲數據不足，不能完成截取')
                    writer.writeframesraw(block)
                    count-=size


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('master',type=Path)
    p.add_argument('--fps',type=Fraction,required=True,help='全片時間線實際幀率')
    p.add_argument('--span',nargs=2,type=parse_time,action='append',required=True,
                   metavar=('IN_SEC','OUT_SEC'),help='全片秒數或分秒時碼，可重複。按輸入順序拼接，出點不含')
    p.add_argument('--wav',type=Path,help='與全片同步的 PCM WAV')
    p.add_argument('--out',type=Path,help='新目錄。缺省只預檢，不寫檔案')
    args=p.parse_args()
    rows,total=read_master(args.master)
    out=plan(rows,total,args.span,args.fps)
    if args.wav:
        save_audio(args.wav,out,args.fps,total,None)
    if args.out:
        args.out.mkdir(parents=True,exist_ok=False)
        if args.wav:
            save_audio(args.wav,out,args.fps,total,args.out)
        srt=[]
        for i,(a,b,s) in enumerate(out['cues'],1):
            text=s.replace('*','').replace('|','\n')
            srt.append(f'{i}\n{clock(a,args.fps)} --> {clock(b,args.fps)}\n{text}\n\n')
        if srt:
            (args.out/'review.srt').write_text(''.join(srt),encoding='utf-8-sig')
        (args.out/'edl.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f"{len(out['clips'])} 段，{out['frames']} 幀，{float(out['frames']/args.fps):.3f} 秒，未加片尾")
    if not out['cues']:
        print('無原字幕，需先精聽並另制字幕')
    if out['review']:
        print('以下字幕在剪點處只保留了部分原聲，須重聽修訂', [c['cue'] for c in out['review']])


if __name__=='__main__':
    try:
        main()
    except (KeyError,ValueError,TypeError,ZeroDivisionError,OSError,EOFError,wave.Error) as exc:
        sys.exit(f'選段失敗，{exc}')
