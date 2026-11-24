"""Local H.264 assembly for product videos. All input paths are server-generated."""
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .kb import _public_host
from .visual import VisualError

FPS = 25
SCALE = 'scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1'
ENCODE = ['-c:v','libx264','-threads','2','-preset','veryfast','-crf','19','-maxrate','6M','-bufsize','8M','-pix_fmt','yuv420p','-movflags','+faststart']


def fetch(url, target, max_bytes):
    for _ in range(5):
        u = urlsplit(url)
        if u.scheme != 'https' or u.username or u.password or u.port not in (None,443) or not u.hostname or not _public_host(u.hostname):
            raise VisualError('Недоступный адрес медиафайла.')
        with httpx.stream('GET',url,timeout=75,follow_redirects=False) as response:
            if response.is_redirect and response.headers.get('location'):
                url = str(response.url.join(response.headers['location']))
                continue
            response.raise_for_status()
            size = 0
            with target.open('wb') as out:
                for chunk in response.iter_bytes(65536):
                    size += len(chunk)
                    if size > max_bytes:
                        raise VisualError('Медиафайл превышает допустимый размер.')
                    out.write(chunk)
            return
    raise VisualError('Слишком много перенаправлений при загрузке медиа.')


def ffmpeg(*args):
    subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-nostdin','-y',
                    '-protocol_whitelist','file,pipe','-filter_complex_threads','1','-filter_threads','1',
                    *map(str,args)],check=True,timeout=180,capture_output=True)


def normalize(source, first, seconds, dest):
                                                                                  
    graph = (f'[0:v]{SCALE},fps={FPS},trim=end_frame=1,setpts=PTS-STARTPTS,format=yuv420p[a];'
             f'[1:v]{SCALE},fps={FPS},trim=start_frame=1,setpts=PTS-STARTPTS,format=yuv420p[b];'
             '[a][b]concat=n=2:v=1:a=0[out]')
    ffmpeg('-loop','1','-framerate',FPS,'-i',first,'-f','mov','-i',source,'-filter_complex',graph,
           '-map','[out]','-an','-frames:v',seconds*FPS,*ENCODE,dest)
    verify(dest,seconds)


def verify(path, seconds):
    if not path.is_file() or path.stat().st_size > 50_000_000:
        raise VisualError('Готовый файл превышает 50 МБ или отсутствует.')
    n = subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_entries','stream=nb_frames',
                                 '-of','default=nw=1:nk=1',str(path)],timeout=20)
    if int(n.strip()) != seconds*FPS:
        raise VisualError('Длина созданного клипа отличается от ТЗ.')


def last_frame(path, seconds, dest):
    ffmpeg('-ss',f'{seconds - 1/FPS:.2f}','-i',path,'-frames:v',1,dest)
    if not dest.is_file():
        raise VisualError('Не удалось извлечь кадр для продолжения.')


def join(paths, seconds, dest):
    manifest = Path(dest).with_suffix('.txt')
                                                                                  
    manifest.write_text(''.join(f"file '{p.name}'\n" for p in paths))
    ffmpeg('-f','concat','-safe','1','-i',manifest,'-c','copy','-movflags','+faststart',dest)
    verify(dest,seconds)
