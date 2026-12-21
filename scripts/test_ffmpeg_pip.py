#!/usr/bin/env python3
import subprocess, sys
import imageio_ffmpeg
exe = imageio_ffmpeg.get_ffmpeg_exe()
print('[ffp] ffmpeg exe:', exe, flush=True)
r = subprocess.run([exe, '-version'], capture_output=True, text=True)
print('[ffp] version rc=', r.returncode, (r.stdout or '')[:120].replace('\n',' '), flush=True)
# 是否有 ffprobe
import os
d = os.path.dirname(exe)
print('[ffp] dir:', d, 'files:', os.listdir(d)[:10], flush=True)
# 测试封面 scale
r2 = subprocess.run([exe,'-y','-f','lavfi','-i','color=c=red:s=1280x720','-frames:v','1','/tmp/t.jpg'], capture_output=True, text=True)
print('[ffp] make jpg rc=', r2.returncode, (r2.stderr or '')[-100:], flush=True)
r3 = subprocess.run([exe,'-y','-i','/tmp/t.jpg','-vf','scale=trunc(ih*2/3):ih','-q:v','3','/tmp/tp.jpg'], capture_output=True, text=True)
print('[ffp] scale rc=', r3.returncode, (r3.stderr or '')[-100:], flush=True)
