"""Authenticated video workflow for one product in Visual."""
import json
import threading

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from . import auth, higgsfield, product_video as video, visual
from .web import _audit, conn, current_user

router = APIRouter(prefix='/api/shops/{shop}/visual/{pid}/video')


def project(c,u,shop,pid,write=False):
    if u.get('_mcp') or not auth.can(auth.shop_role(c,u,shop),'editor' if write else 'viewer'):
        raise HTTPException(403,'Нет доступа к видео этого магазина.')
    try:
        p = visual.project(c,shop,pid)
    except visual.VisualError:
        raise HTTPException(404,'Проект не найден.') from None
    if p['archived']:
        raise HTTPException(404,'Проект в архиве.')
    return p


def call(fn,*args,**kwargs):
    try:
        return fn(*args,**kwargs)
    except visual.VisualError as exc:
        raise HTTPException(400,str(exc)) from None
    except higgsfield.HFServiceError as exc:
        raise HTTPException(503,str(exc)) from None
    except httpx.TimeoutException:
        raise HTTPException(504,'Higgsfield не ответил вовремя. Попробуй позже.') from None
    except (higgsfield.HFError,httpx.HTTPError):
        raise HTTPException(503,'Не удалось получить ответ Higgsfield. Попробуй позже.') from None


def audit(c,u,shop,pid,event):
    _audit(c,u,higgsfield.shop_ws(c,shop),'visual/video/'+event,{'shop':shop,'project':pid})
    c.commit()


@router.get('')
def state(shop:int,pid:int,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid)
    r = video.get(c,pid)
    data = {k:r[k] for k in ('state','stage','problem','revision','target','source_file','model','cover_seconds','analysis','brief','scenes','script_notes','total_seconds')} if r else {'revision':0}
    return {**data,'models':video.MODELS,'clips':[int(k) for k,v in r['clips'].items() if v.get('file')] if r else [],
            'quoted_credits':float(r['credit_limit']) if r and r['state']=='quoted' else None,
            'main':bool(r and r['main_file']), 'funnel':(r['funnel'] or [sc['goal'] for sc in r['scenes']]) if r else [],
            'final':bool(r and r['final_file']),'connected':higgsfield.connected(c,shop)}


class Revision(BaseModel):
    revision:int = Field(ge=0)


class Options(Revision):
    model:str
    cover_seconds:int = Field(ge=3,le=5)
    target:int = Field(ge=1,le=4)
    total_seconds:int | None = Field(default=None,ge=25,le=30)


class Estimate(Options):
    with_cover:bool = False


class Prepare(Options):
    source:int | None = None


class Start(Prepare):
    credit_limit:float = Field(ge=0,allow_inf_nan=False)


@router.post('/prepare')
def prepare(shop:int,pid:int,body:Prepare,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid,True)
    call(video.enqueue,c,shop,pid,u['id'],body.revision,body.model,body.cover_seconds,body.target,0,body.source,prepare=True,total=body.total_seconds)
    audit(c,u,shop,pid,'prepare')
    video.kick(shop,pid)
    return {'ok':True}


@router.post('/estimate')
def estimate(shop:int,pid:int,body:Estimate,u=Depends(current_user),c=Depends(conn)):
    p = project(c,u,shop,pid,True)
    r = video.get(c,pid)
    if (r['revision'] if r else 0)!=body.revision or (r and r['state'] in ('running','preparing')):
        raise HTTPException(409,'Проект изменился. Обнови данные.')
    if body.with_cover and r and r.get('source_file'):
        call(video.enforce_sources,c,shop,p,r,None)
    if body.with_cover:
        call(video.access,c,shop,u['id'])
    return {'credits':call(video.amounts,c,shop,r,body.model,body.cover_seconds,body.target,with_cover=body.with_cover,total=body.total_seconds)}


@router.post('/run')
def start(shop:int,pid:int,body:Start,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid,True)
    call(video.enqueue,c,shop,pid,u['id'],body.revision,body.model,body.cover_seconds,body.target,body.credit_limit,body.source,total=body.total_seconds)
    audit(c,u,shop,pid,'run')
    video.kick(shop,pid)
    return {'ok':True}


@router.post('/direct')
def direct(shop:int,pid:int,body:Prepare,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid,True)
    if body.target==4 and body.total_seconds is None:
        raise HTTPException(400,"Выберите длительность полного ролика")
    call(video.enqueue,c,shop,pid,u['id'],body.revision,body.model,body.cover_seconds,body.target,0,body.source,
         direct=True,total=body.total_seconds)
    audit(c,u,shop,pid,'direct')
    video.kick(shop,pid)
    return {'ok':True}


class ImportBrief(Revision):
    text:str = Field(min_length=1,max_length=5000)
    kind:str
    cover_seconds:int = Field(default=5,ge=3,le=5)


@router.put('/brief_file')
def import_brief(shop:int,pid:int,body:ImportBrief,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid,True)
    row = call(video.editable,c,pid,body.revision)
    contents = call(video.text_field,body.text,"ТЗ")
    if body.kind not in ('cover','main','full'):
        raise HTTPException(400,"Выберите назначение ТЗ")
    cover = body.kind=='cover'
    use_as_cover = cover or (body.kind=='full' and not row['clips'].get('0',{}).get('file'))
    if any(not item.get('file') for item in row['clips'].values()):
        raise HTTPException(409,"Дождитесь результата отправленных сцен")
    clips = {} if use_as_cover else {k:v for k,v in row['clips'].items() if k=='0'}
    c.execute("""UPDATE vis_video_projects SET brief=%s,cover_seconds=%s,script_notes=%s,analysis=%s,scenes='[]',clips=%s,
                 main_file=NULL,final_file=NULL,funnel=NULL,state='idle',stage=%s,problem=NULL,revision=revision+1
                 WHERE project_id=%s""",(contents if use_as_cover else row['brief'],body.cover_seconds if use_as_cover else row['cover_seconds'],
                 row['script_notes'] if cover else contents,None if use_as_cover else row['analysis'],json.dumps(clips),
                 'Загружено ТЗ обложки' if cover else 'Загружено ТЗ основной части',pid))
    audit(c,u,shop,pid,'brief_file')
    return {'ok':True}


class Draft(BaseModel):
    revision:int
    brief:str = Field(max_length=5000)
    scenes:list[dict] = Field(max_length=5)


@router.put('/draft')
def edit(shop:int,pid:int,body:Draft,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid,True)
    call(video.edit,c,shop,pid,body.revision,body.brief,body.scenes)
    audit(c,u,shop,pid,'edit')
    return {'ok':True}


class Source(BaseModel):
    revision:int
    file:int | None = None


@router.put('/source')
def source(shop:int,pid:int,body:Source,u=Depends(current_user),c=Depends(conn)):
    p = project(c,u,shop,pid,True)
    row = call(video.editable,c,pid,body.revision)
    if any(not x.get('file') for x in row['clips'].values()):
        raise HTTPException(409,'У проекта есть незавершённая отправка.')
    if not (body.file or p['nm_id']):
        raise HTTPException(400,'Выбери обложку товара.')
    fid = call(video.copy_source,c,shop,pid,u['id'],body.file) if body.file else None
    c.execute("""UPDATE vis_video_projects SET source_file=%s,script_notes=NULL,cover_media=NULL,analysis=NULL,brief=NULL,scenes='[]',clips='{}',
                 final_file=NULL,main_file=NULL,funnel=NULL,state='idle',stage='',problem=NULL,revision=revision+1 WHERE project_id=%s""",(fid,pid))
    audit(c,u,shop,pid,'source')
    return {'ok':True}


@router.post('/script')
def script(shop:int,pid:int,body:Revision,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid,True)
    row = call(video.editable,c,pid,body.revision)
    clip = row['clips'].get('0',{}).get('file')
    if not clip or not (video.directory(shop,pid)/clip).is_file() or row['scenes']:
        raise HTTPException(409,'Для подготовки сценария нужна готовая обложка без сценария.')
                                                                                   
    call(video.enqueue,c,shop,pid,u['id'],body.revision,row['model'],row['cover_seconds'],3,0)
    audit(c,u,shop,pid,'script')
    video.kick(shop,pid)
    return {'ok':True}


@router.post('/assemble')
def assemble(shop:int,pid:int,body:Revision,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid,True)
    row = call(video.editable,c,pid,body.revision)
    root = video.directory(shop,pid)
    files = [row['clips'].get(str(i),{}).get('file') for i in range(6)]
    if len(row['scenes'])!=5 or not all(f and (root/f).is_file() for f in files):
        raise HTTPException(409,'Для сборки нужны готовая обложка и пять сцен.')
    call(video.assemble,c,pid,row,root,[root/f for f in files])
    audit(c,u,shop,pid,'assemble')
    return {'ok':True}


def filename(row,slot):
    if not row:
        return None
    if slot in ('main','final'):
        return row[slot+'_file']
    return row['clips'].get(slot,{}).get('file')


@router.post('/library/{kind}')
def save_to_library(shop:int,pid:int,kind:str,body:Revision,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid,True)
    row = video.get(c,pid,True)
    if not row or row['revision']!=body.revision or kind not in ('cover','main','final'):
        raise HTTPException(409,'Обнови проект и выбери готовый ролик.')
    name = filename(row,'0' if kind=='cover' else kind)
    if not name or not (video.directory(shop,pid)/name).is_file():
        raise HTTPException(404,'Готовый файл отсутствует.')
    c.execute("""INSERT INTO vis_video_library(project_id,kind,filename,revision) VALUES(%s,%s,%s,%s)
                 ON CONFLICT(project_id,kind,filename) DO NOTHING""",(pid,kind,name,row['revision']))
    audit(c,u,shop,pid,'library')
    return {'ok':True}


library_router = APIRouter(prefix='/api/shops/{shop}/visual_videos')


def library_access(c,u,shop):
    if u.get('_mcp') or not auth.can(auth.shop_role(c,u,shop),'viewer'):
        raise HTTPException(403,'Нет доступа к видео этого магазина.')


@library_router.get('')
def library(shop:int,u=Depends(current_user),c=Depends(conn)):
    library_access(c,u,shop)
    return {'rows':c.execute("""SELECT l.id,l.kind,l.revision,l.saved_at,p.nm_id,p.title,n.vendor_code
                      FROM vis_video_library l JOIN vis_projects p ON p.id=l.project_id
                      LEFT JOIN nomenclature n ON n.account_id=p.account_id AND n.nm_id=p.nm_id
                      WHERE p.account_id=%s ORDER BY l.id DESC""",(shop,)).fetchall()}


@library_router.get('/{item_id}')
def saved_media(shop:int,item_id:int,download:bool=False,u=Depends(current_user),c=Depends(conn)):
    library_access(c,u,shop)
    r = c.execute("""SELECT l.project_id,l.filename FROM vis_video_library l JOIN vis_projects p ON p.id=l.project_id
                     WHERE p.account_id=%s AND l.id=%s""",(shop,item_id)).fetchone()
    if not r or not (path:=video.directory(shop,r['project_id'])/r['filename']).is_file():
        raise HTTPException(404,'Ролик не найден.')
    return FileResponse(path,media_type='video/mp4',filename=f'video-{item_id}.mp4',
                        content_disposition_type='attachment' if download else 'inline',headers={'Cache-Control':'private, no-cache'})


@router.get('/media/{slot}')
def media(shop:int,pid:int,slot:str,download:bool=False,u=Depends(current_user),c=Depends(conn)):
    project(c,u,shop,pid)
    row = video.get(c,pid)
    name = filename(row,slot)
    if not name:
        raise HTTPException(404,'Видео ещё не готово.')
    path = video.directory(shop,pid)/name
    if not path.is_file():
        raise HTTPException(404,'Файл видео недоступен.')
    return FileResponse(path,media_type='video/mp4',filename=f'product-{pid}-{slot}.mp4',
                        content_disposition_type='attachment' if download else 'inline',headers={'Cache-Control':'private, no-cache'})


@router.on_event('startup')
def resume():
    threading.Thread(target=video.recover,daemon=True).start()
