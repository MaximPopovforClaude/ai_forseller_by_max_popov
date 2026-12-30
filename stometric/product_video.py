"""Durable per-project product video workflow. Paid submissions are journalled before HTTP."""
import json
import math
import re
import threading
import time
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import assistant, auth, db, higgsfield as hf, video_media as media, visual, visual_ai
from .visual import VisualError

MODELS = {'kling2_6':'Kling 2.6', 'kling3_0':'Kling 3.0', 'kling3_0_turbo':'Kling 3.0 Turbo'}
SCENE_FIELDS = ('goal','message','shot','action','camera','reference','transition')
GUARD = ('Сохрани форму, цвет, комплектацию, пропорции, логотип и надписи исходного товара. '
         'Покажи только подтверждённые свойства. Не дорисовывай текст и детали товара.')
COVER_PROMPT = ('Изучи приложенный первый слайд. Ответь на русском объектом JSON с текстовыми полями analysis и brief. '
                'В analysis опиши видимые предметы, их положение, свет, надписи и бренд. В brief распиши исходный кадр, '
                'естественное движение, один выразительный немного гротескный акцент на свойстве товара, камеру и финал. ')
SCRIPT_PROMPT = ('Составь второе ТЗ, только продолжение после обложки. Ровно пять сцен по 2–5 целых секунд, '
                 'с обложкой весь ролик 25–30 секунд. Каждая сцена отвечает на отдельный вопрос покупателя. '
                 'Используй ненавязчивый акцент на настоящем бренде, если он известен. Для каждой реши, '
                 'продолжить предыдущий кадр или начать новый план с референса товара. Верни JSON {"scenes":[...]} '
                 'с полями seconds, start ("continue" или "cut"), goal, message, shot, action, camera, reference, transition. ')


def text_field(value, title):
    if not isinstance(value,str) or not value.strip() or len(value)>5000:
        raise VisualError(f'Проверь поле «{title}» (1–5000 знаков).')
    return value.strip()


def validate_scenes(items, cover):
    if not isinstance(items,list) or len(items)!=5:
        raise VisualError('В сценарии должно быть пять сцен после обложки.')
    scenes = []
    for item in items:
        if not isinstance(item,dict) or type(item.get('seconds')) is not int or not 2<=item['seconds']<=5 or item.get('start') not in ('continue','cut'):
            raise VisualError('Для каждой сцены нужны длительность 2–5 с и вид перехода.')
        fid = item.get('reference_id')
        if fid is not None and (type(fid) is not int or fid<=0):
            raise VisualError('Проверь выбранный исходник сцены.')
        scenes.append({'reference_id':fid,**{k:text_field(item.get(k),k) for k in SCENE_FIELDS},'seconds':item['seconds'],'start':item['start']})
    if not 25 <= cover+sum(s['seconds'] for s in scenes) <= 30:
        raise VisualError('Общая длительность с обложкой должна быть 25–30 секунд.')
    return scenes


def scene_times(cover, total):
    if not 25 <= total <= min(30,cover+25):
        raise VisualError("Выбери доступную длительность видео с учётом обложки.")
    seconds, extra = divmod(total-cover,5)
    return [seconds + int(i<extra) for i in range(5)]


def check_references(c,shop,pid,scenes):
    ids = {s.get('reference_id') for s in scenes if s.get('reference_id')}
    if ids:
        have = {r["id"] for r in visual.render_sources(c,pid)}
        if ids - have:
            raise VisualError('Исходник сцены должен принадлежать этому проекту.')


def params(model, seconds):
    if model not in MODELS:
        raise VisualError('Выбери доступную модель Higgsfield.')
    duration = 5 if model=='kling2_6' else max(3,seconds)
    options = {'sound':False} if model=='kling2_6' else {'sound':'off','mode':'std'} if model=='kling3_0' else {'resolution':'720p'}
    return {'model':model,'duration':duration,'aspect_ratio':'9:16','count':1,'use_unlim':False,**options}


def _quoted_credits(reply, model):
    if not isinstance(reply, dict) or reply.get('error'):
        return None
    if 'cost' in reply or not isinstance(reply.get('text'), str):
        return reply.get('cost')
                                                                         
    lines = reply['text'].strip().splitlines()
    if lines and lines[-1].startswith('quote_ref '):
        lines.pop()
    text = '\n'.join(lines).strip()
    if text.startswith('{'):
        payload = json.loads(text)
        return payload.get('cost') if isinstance(payload, dict) and not payload.get('error') else None
    number = r'([0-9]+(?:\.[0-9]+)?)'
    match = re.fullmatch(r'Cost preflight for ' + re.escape(model) + r': ' + number
                         + r' credits? \(' + number + r' exact\)\. No job submitted\.', text)
    return {'credits': match[1], 'credits_exact': match[2]} if match else None


def cost(client, settings):
    try:
        data = _quoted_credits(client.call('estimate_video_cost', params=settings), settings['model'])
        if not isinstance(data, dict):
            raise ValueError
        prices = [Decimal(str(data[k])) for k in ('credits_exact','credits') if data.get(k) is not None]
        if not prices or any(not p.is_finite() or p<0 for p in prices):
            raise ValueError
        return max(prices)
    except (ValueError, ArithmeticError, TypeError) as exc:
        raise VisualError('В ответе Higgsfield нет подтверждённой стоимости в кредитах.') from exc


def get(c, pid, lock=False):
    return c.execute('SELECT * FROM vis_video_projects WHERE project_id=%s'+(' FOR UPDATE' if lock else ''),(pid,)).fetchone()


def editable(c,pid,revision):
    c.execute('INSERT INTO vis_video_projects(project_id) VALUES(%s) ON CONFLICT DO NOTHING',(pid,))
    row = get(c,pid,True)
    if row['revision']!=revision or row['state'] in ('running','preparing'):
        raise VisualError('Проект уже изменился или выполняется. Обнови данные.')
    return row


def settings(row, model, cover):
    if model not in MODELS or type(cover) is not int or not 3<=cover<=5:
        raise VisualError('Выбери модель и длительность обложки 3–5 секунд.')
    if not row or (model==row['model'] and cover==row['cover_seconds']):
        return
    if any(not clip.get('file') for clip in row['clips'].values()):
        raise VisualError('Сначала уточни результат уже отправленного клипа.')


def amounts(c,shop,row,model,cover,target,*,with_cover=False,total=None):
    settings(row,model,cover)
    if target not in (1,2,3,4):
        raise VisualError('Неизвестный режим видео.')
    if target==1:
        return Decimal(0)
    same_setup = row and row['model']==model and row['cover_seconds']==cover
    durations = [cover]
    if target==4:
        existing = [s['seconds'] for s in row['scenes']] if same_setup else []
        if total is not None:
            requested = scene_times(cover,total)
            durations += existing if existing and cover+sum(existing)==total else requested
        else:
            durations += existing or [5]*5
    clips = row['clips'] if same_setup else {}
    missing = {i:params(model,seconds)['duration'] for i,seconds in enumerate(durations) if str(i) not in clips}
    if not missing:
        return Decimal(0)
    client = hf.Client(c,shop)
    total = Decimal(0)
    if with_cover and 0 in missing and row and row.get('source_file') and row.get('brief') and cover==row['cover_seconds']:
        first = Path(visual.file_path(c,shop,row['source_file'])['path'])
        total = cost(client,clip_params(c,client,row,model,missing.pop(0),row['brief'],first,True))
    remaining = list(missing.values())
    return total + sum(cost(client,params(model,d))*remaining.count(d) for d in set(remaining))


def edit(c,shop,pid,revision,brief,scenes):
    row = editable(c,pid,revision)
    if not row['brief']:
        raise VisualError('Сначала подготовь ТЗ обложки.')
    brief = text_field(brief,'ТЗ обложки')
    scenes = validate_scenes(scenes,row['cover_seconds']) if scenes else []
    check_references(c,shop,pid,scenes)
    if bool(scenes)!=bool(row['scenes']):
        raise VisualError('Сначала подготовь сценарий продолжения.')
    if brief!=row['brief']:
        keep = 0
        scenes = []
    else:
        keep = next((i+1 for i,(a,b) in enumerate(zip(scenes,row['scenes'])) if a!=b),6)
    if keep<6 and any(not x.get('file') for k,x in row['clips'].items() if int(k)>=keep):
        raise VisualError('У изменённой сцены есть незавершённая отправка в Higgsfield.')
    clips = {k:v for k,v in row['clips'].items() if int(k)<keep}
    c.execute("""UPDATE vis_video_projects SET brief=%s,scenes=%s,clips=%s,main_file=%s,funnel=%s,final_file=%s,revision=revision+1,
                 state=CASE WHEN state='quoted' THEN 'done' ELSE state END,
                 stage=CASE WHEN state='quoted' THEN 'Готово' ELSE stage END
                 WHERE project_id=%s""",(brief,json.dumps(scenes),json.dumps(clips),row['main_file'] if keep==6 else None,json.dumps(row['funnel']) if keep and row['funnel'] else None,row['final_file'] if keep==6 else None,pid))


def copy_source(c,shop,pid,uid,fid):
    r = c.execute("""SELECT path,name,mime FROM vis_files WHERE account_id=%s AND project_id=%s
                     AND id=%s AND kind='source'""",(shop,pid,fid)).fetchone()
    if not r or fid not in {f['id'] for f in visual.render_sources(c,pid)}:
        raise VisualError('Выбери обложку из разрешённых исходников этого проекта.')
    return visual.save(c,shop,pid,'render',r['name'],Path(r['path']).read_bytes(),uid,'Обложка видео',r['mime'])['id']


def enforce_sources(c,shop,p,row,source):
    pid = p["id"]
    if p.get("source_mode","legacy") != "legacy":
        allowed = visual.render_sources(c,pid)
        if row["source_file"]:
            saved = visual.file_path(c,shop,row["source_file"])
            if not any(r["sha"]==saved["sha"] for r in allowed):
                raise VisualError("Выбери разрешённую обложку и нажми «Начать с выбранной обложки».")
        elif not any(r["id"]==source for r in allowed):
            raise VisualError("Загрузи или отметь фото проекта и выбери исходный слайд.")
        check_references(c,shop,pid,row["scenes"])



def enqueue(c,shop,pid,uid,revision,model,cover,target,cap,source=None,*,prepare=False,direct=False,total=None):
    c.execute('SELECT id FROM vis_projects WHERE id=%s AND account_id=%s FOR UPDATE',(pid,shop))
    p = visual.project(c,shop,pid)
    row = editable(c,pid,revision)
    settings(row,model,cover)
    if total is not None:
        if target!=4:
            raise VisualError("Общая длительность задаётся для полного ролика.")
        times = scene_times(cover,total)
        if row["scenes"] and sum(s["seconds"] for s in row["scenes"])+cover==total:
            times = [s["seconds"] for s in row["scenes"]]
        if any(i and str(i) in row["clips"] and row["clips"][str(i)].get("seconds")!=n
               for i,n in enumerate(times,1)):
            raise VisualError("Выбранная длительность отличается от уже отправленных сцен.")
    enforce_sources(c,shop,p,row,source)
    if source is not None and (row['source_file'] or not c.execute(
            "SELECT 1 FROM vis_files WHERE id=%s AND account_id=%s AND project_id=%s AND kind='source'",(source,shop,pid)).fetchone()):
        raise VisualError('Выбери исходную обложку из этого проекта.')
    if not p['nm_id'] and not (row['source_file'] or source):
        raise VisualError('Выбери первый слайд из исходников товара.')
    if not assistant.access(c,shop,uid).get('ok'):
        raise VisualError('Нейросеть недоступна для этого магазина.')
    if any(x.get('phase')=='submitting' for x in row['clips'].values()):
        raise VisualError('Higgsfield не подтвердил идентификатор отправки. Сначала требуется сверка с историей провайдера.')
    if direct:
        if target not in (2,3,4) or prepare or not hf.connected(c,shop):
            raise VisualError("Для создания видео подключи Higgsfield.")
        required = Decimal(0)
    elif prepare:
        if target not in (2,3,4) or row['brief'] or row['clips'] or row['scenes'] or row['final_file']:
            raise VisualError('Проект уже подготовлен. Обнови данные перед расчётом.')
        required = Decimal(0)
    elif (row['state']=='quoted' and row['target']==target and row['model']==model
          and row['cover_seconds']==cover and row.get('total_seconds')==total):
        required = row['credit_limit']
        if Decimal(str(cap)) != required:
            raise VisualError('Подтверди рассчитанную стоимость выбранного видео.')
    elif target in (2,3,4) and (not row['brief'] or row['cover_seconds']!=cover):
                                                                             
                                                                                  
        required = Decimal(0)
    else:
        required = amounts(c,shop,row,model,cover,target,with_cover=True,total=total)
    if not math.isfinite(cap) or cap<0 or Decimal(str(cap)) < required:
        raise VisualError('Стоимость изменилась. Получи новую оценку.')
                                                                                
                                                   
    c.execute('SELECT id FROM vis_projects WHERE id=%s AND account_id=%s FOR UPDATE',(pid,shop))
    p = visual.project(c,shop,pid)
    row = editable(c,pid,revision)
    enforce_sources(c,shop,p,row,source)
    if source is not None:
        source = copy_source(c,shop,pid,uid,source)
    changed = row['model']!=model or row['cover_seconds']!=cover
    scenes = [] if changed else row['scenes']
    if total and scenes and cover+sum(s["seconds"] for s in scenes)!=total:
        scenes = [{**sc,"seconds":n} for sc,n in zip(scenes,scene_times(cover,total))]
    c.execute("""UPDATE vis_video_projects SET created_by=%s,target=%s,model=%s,cover_seconds=%s,credit_limit=%s,
                 direct_render=%s,total_seconds=%s,reserved=0,source_file=coalesce(source_file,%s),state=%s,problem=NULL,stage='В очереди',
                 brief=%s,scenes=%s,clips=%s,funnel=%s,main_file=%s,final_file=%s,revision=revision+1 WHERE project_id=%s""",
              (uid,target,model,cover,cap,direct,total,source,'preparing' if prepare else 'running',None if row['cover_seconds']!=cover and row.get('analysis') else row['brief'],
               json.dumps(scenes), json.dumps({} if changed else row['clips']),
               None if changed or not row['funnel'] else json.dumps(row['funnel']),None if changed else row['main_file'],None if changed else row['final_file'],pid))


def directory(shop,pid):
    return visual.DIR/str(shop)/'videos'/str(pid)


def cover_file(c,shop,p,uid,root):
    from .cardcompare import photo
    url = photo(c,p['nm_id'])
    if not url or not visual_ai._card(c,shop,p['nm_id']):
        raise VisualError('Первая фотография WB недоступна. Выбери исходную обложку проекта.')
    with TemporaryDirectory(dir=root) as temp:
        path = Path(temp)/'cover.webp'
        media.fetch(url.split('/images/')[0]+'/images/big/1.webp',path,visual.MAX_FILE)
        return visual.save(c,shop,p['id'],'render','Видеообложка WB.webp',path.read_bytes(),uid,'Первая фотография карточки WB')['id']


def checkpoint(c,pid,**fields):
    allowed = {'analysis','brief','scenes','clips','source_file','final_file','state','stage','reserved','problem','credit_limit','funnel','main_file'}
    if not fields.keys()<=allowed:
        raise ValueError('Invalid video fields')
    args = [json.dumps(v,ensure_ascii=False) if k in ('scenes','clips','funnel') else v for k,v in fields.items()]
    c.execute('UPDATE vis_video_projects SET '+','.join(k+'=%s' for k in fields)+' WHERE project_id=%s',(*args,pid))
    c.commit()


def access(c,shop,uid):
    user = c.execute('SELECT id,is_active FROM users WHERE id=%s AND is_active',(uid,)).fetchone()
    if not user or not auth.can(auth.shop_role(c,user,shop),'editor'):
        raise VisualError('У создателя запуска больше нет доступа редактора к магазину.')
    route = assistant.access(c,shop,uid)
    if not route.get('ok'):
        raise VisualError('Доступ к нейросети для этого запуска изменился.')
    c._ai_actor_id = uid
    return route['key']


def _agent_run(key, shop, row, stage, role):
    from contextlib import nullcontext
    from .aireport import SUBSCRIPTION

    if key != SUBSCRIPTION:
        return nullcontext()
    from .platform_agents import execution

    project_id, revision = row['project_id'], row['revision']
    return execution(shop, role, 'product_video', actor_id=row['created_by'], lane='interactive',
                     reference=f'{project_id}:{revision}:{stage}',
                     subject={'project_id':project_id, 'revision':revision, 'stage':stage})


def clip_params(c,client,row,model,seconds,prompt,first,is_cover):
    config = params(model,seconds)
    cached = row.get('cover_media') or {}
    mid = cached.get('id') if is_cover and cached.get('connection')==client.connection_id else None
    if not mid:
        with TemporaryDirectory() as temp:
            ref = Path(temp)/'frame.png'
            media.ffmpeg('-i',first,'-vf',media.SCALE,'-frames:v',1,ref)
            mid = hf.upload(client,ref.read_bytes(),'image/png','product-frame.png')
        if is_cover:
            updated = c.execute("""UPDATE vis_video_projects SET cover_media=%s
                                   WHERE project_id=%s AND source_file=%s AND revision=%s RETURNING project_id""",
                                (json.dumps({'id':mid,'connection':client.connection_id}),row['project_id'],row['source_file'],row['revision'])).fetchone()
            c.commit()
            if not updated:
                raise VisualError('Обложка или проект изменились. Обнови данные.')
    if is_cover and prompt==row.get("script_notes"):
        prompt = "Оживи первый кадр. Используй только вступление из ТЗ полного ролика. Остальные сцены будут сняты отдельно.\n"+prompt
    config.update(prompt=(prompt[:4700]+' '+GUARD),medias=[{'role':'start_image','value':mid}])
    return config


def render_clip(c,shop,pid,row,index,seconds,prompt,first,root):
    k = str(index)
    clips = row['clips']
    item = clips.get(k,{})
    if item.get('file'):
        return root/item['file']
    client = hf.Client(c,shop)
    if not item.get('job'):
        if item.get('phase')=='submitting':
            raise VisualError('Higgsfield не подтвердил номер отправки. Повтор заблокирован до сверки.')
        config = clip_params(c,client,row,row['model'],seconds,prompt,first,index==0)
        reserved = row['reserved']
        if not row.get('direct_render'):
            reserved += cost(client,config)
        if not row.get('direct_render') and reserved>row['credit_limit']:
            raise VisualError('Цена Higgsfield выросла. Для продолжения нужна новая оценка.')
        item = clips[k] = {'phase':'submitting','seconds':seconds}
        checkpoint(c,pid,clips=clips,reserved=reserved)
        result = client.call('generate_video_batch',requests=[{'index':0,'params':config}],
                             context='Animate an approved product storyboard')
        job = next((j.get('job_id') for j in result.get('jobs',[]) if j.get('index')==0),None)
        if not job:
            raise VisualError('Higgsfield не подтвердил номер отправки. Проверь историю кабинета.')
        item.update(job=job,phase='submitted')
        checkpoint(c,pid,clips=clips)
    deadline = time.monotonic()+1200
    while time.monotonic()<deadline:
        job = hf.wait(client,item['job'])
        if job.get('status')=='completed' and job.get('result_url'):
            with TemporaryDirectory(dir=root) as temp:
                source = Path(temp)/'source.mp4'
                media.fetch(job['result_url'],source,100_000_000)
                name = uuid4().hex+'.mp4'
                media.normalize(source,first,seconds,root/name)
            item.update(file=name,phase='done')
            checkpoint(c,pid,clips=clips)
            return root/name
        if job.get('status') in ('failed','canceled','nsfw','ip_detected'):
                                                                      
            del clips[k]
            checkpoint(c,pid,clips=clips)
            raise VisualError('Higgsfield завершил сцену со статусом '+job['status']+'.')
        if job.get('status')=='lookup_failed' and not job.get('retryable'):
            break
        time.sleep(3)
    raise VisualError('Клип ещё не получен. Продолжение проверит существующий номер Higgsfield.')


def process(c,shop,pid):
    from .aireport import SUBSCRIPTION

    row = get(c,pid)
    if not row or row['state'] not in ('running','preparing'):
        return
                                                                         
                                                                          
    unconfirmed_legacy = (
        (row['stage'] == 'Анализ обложки и ТЗ' and not row['brief'])
        or (row['stage'] == 'Цели и воронка основной части'
            and not row.get('funnel') and not row.get('script_notes'))
        or (row['stage'] == 'ТЗ по сценам основной части' and not row['scenes'])
    )
    if unconfirmed_legacy:
        raise VisualError('Предыдущий вызов ИИ не подтверждён сохранённым результатом. Автоматического повтора нет.')
    uid = row['created_by']
    key = access(c,shop,uid)
    p = visual.project(c,shop,pid)
    if p['archived']:
        raise VisualError('Проект в архиве.')
    if p.get('source_mode','legacy') != 'legacy':
        enforce_sources(c,shop,p,row,None)
    root = directory(shop,pid)
    root.mkdir(parents=True,exist_ok=True)
    if not row['source_file']:
        checkpoint(c,pid,stage='Получение первого слайда WB')
        fid = cover_file(c,shop,p,uid,root)
        checkpoint(c,pid,source_file=fid)
        row['source_file'] = fid
    first = Path(visual.file_path(c,shop,row['source_file'])['path'])
    if not row['brief']:
        checkpoint(c,pid,stage='Готовлю анализ обложки и ТЗ' if key == SUBSCRIPTION else 'Анализ обложки и ТЗ')
        context = visual_ai._head(c,shop,p)
        c.commit()
        with _agent_run(key, shop, row, 'cover', 'visual') as run:
            answer = visual_ai._ask(key,COVER_PROMPT+GUARD+f" Длительность {row['cover_seconds']} с.\n"+context,[str(first)])
            brief = text_field(answer.get('brief'),'ТЗ обложки')
            checkpoint(c,pid,analysis=text_field(answer.get('analysis'),'Анализ'),brief=brief)
            if run:
                run.result({'project_id':pid, 'stage':'cover'})
    if row['target']>1 and not row.get('direct_render') and (row['state']=='preparing' or not row['brief']):
        row = get(c,pid)
        access(c,shop,uid)
        checkpoint(c,pid,stage='Расчёт стоимости по обложке и ТЗ')
        estimate = amounts(c,shop,row,row['model'],row['cover_seconds'],row['target'],with_cover=True,total=row.get('total_seconds'))
        if row['state']=='preparing':
            checkpoint(c,pid,state='quoted',stage='ТЗ готово. Стоимость рассчитана',credit_limit=estimate)
            return
        if estimate>row['credit_limit']:
            raise VisualError('Стоимость выше подтверждённого лимита. ТЗ сохранено. Получи новую оценку.')
    if row['target']>=2:
        row = get(c,pid)
        access(c,shop,uid)
        if not row['clips'].get('0',{}).get('file'):
            checkpoint(c,pid,stage='Оживление обложки')
        cover = render_clip(c,shop,pid,row,0,row['cover_seconds'],row['brief'],first,root)
    if row['target']>=3 and not row['scenes']:
        key = access(c,shop,uid)
        checkpoint(c,pid,stage='Готовлю цели и воронку основной части' if key == SUBSCRIPTION else 'Цели и воронка основной части')
        with TemporaryDirectory(dir=root) as temp:
            last = Path(temp)/'last.png'
            media.last_frame(cover,row['cover_seconds'],last)
            context = f"Обложка {row['cover_seconds']} с. {row['analysis']}\n{row['brief']}\n"+visual_ai._head(c,shop,p)
            source_ids = visual.render_sources(c,pid)[:6]
            files = [str(first), str(last)]
            for idx,src in enumerate(source_ids):
                path = Path(temp)/f'source-{idx}.jpg'
                path.write_bytes(visual.thumb(c,shop,src['id'],720))
                files.append(str(path))
            references = ', '.join(f"фото {i+3}: reference_id={src['id']}" for i,src in enumerate(source_ids))
            context += '\nПервые два фото — обложка и последний кадр. Для нового плана можно выбрать reference_id из: '+references
            if row.get('script_notes'):
                context += "\nОбязательное ТЗ пользователя на основную часть:\n"+row['script_notes']
            if row.get('total_seconds'):
                context += "\nДлительность каждой из пяти сцен по порядку: "+str(scene_times(row['cover_seconds'],row['total_seconds']))
            c.commit()
            funnel = row.get('funnel')
            if not funnel and not row.get('script_notes'):
                with _agent_run(key, shop, row, 'funnel', 'funnel') as run:
                    result = visual_ai._ask(key,'Спланируй воронку видео после готовой обложки. Верни JSON с полем goals: '
                        'пять коротких целей в порядке показа, от интереса до решения о покупке. Для каждой цели опиши, '
                        'какой вопрос покупателя о товаре она закрывает. '+GUARD+'\n'+context,files)
                    goals = result.get('goals')
                    if not isinstance(goals,list) or len(goals)!=5:
                        raise VisualError('Не удалось получить пять целей основной части.')
                    funnel = [text_field(g,'Цель') for g in goals]
                    checkpoint(c,pid,funnel=funnel)
                    if run:
                        run.result({'project_id':pid, 'stage':'funnel'})
            checkpoint(c,pid,stage='Готовлю ТЗ по сценам основной части' if key == SUBSCRIPTION else 'ТЗ по сценам основной части')
            if funnel:
                context += '\nПоследовательность целей: '+json.dumps(funnel,ensure_ascii=False)
            elif row.get('script_notes'):
                context += '\nРазложи готовое ТЗ по сценам для рендера. Сохрани последовательность, содержание и надписи пользователя.'
            with _agent_run(key, shop, row, 'script', 'visual') as run:
                answer = visual_ai._ask(key,SCRIPT_PROMPT+GUARD+'\n'+context,files)
                items = answer.get('scenes')
                if row.get('total_seconds') and isinstance(items,list) and len(items)==5 and all(isinstance(s,dict) for s in items):
                    items = [{**s,"seconds":n} for s,n in zip(items,scene_times(row["cover_seconds"],row["total_seconds"]))]
                scenes = validate_scenes(items,row['cover_seconds'])
                check_references(c,shop,pid,scenes)
                checkpoint(c,pid,scenes=scenes)
                if run:
                    run.result({'project_id':pid, 'stage':'script'})
    if row['target']==4 and (not row['main_file'] or not row['final_file']):
        row = get(c,pid)
        paths = [cover]
        previous_seconds = row['cover_seconds']
        for i,scene in enumerate(row['scenes'],1):
            access(c,shop,uid)
            checkpoint(c,pid,stage=f'Создание сцены {i} из 5')
            with TemporaryDirectory(dir=root) as temp:
                reference = first
                if scene['start']=='continue':
                    reference = Path(temp)/'last.png'
                    media.last_frame(paths[-1],previous_seconds,reference)
                elif scene.get('reference_id'):
                    check_references(c,shop,pid,[scene])
                    reference = Path(visual.file_path(c,shop,scene['reference_id'])['path'])
                prompt = '\n'.join(scene[k] for k in SCENE_FIELDS)
                paths.append(render_clip(c,shop,pid,get(c,pid),i,scene['seconds'],prompt,reference,root))
                previous_seconds = scene['seconds']
        assemble(c,pid,get(c,pid),root,paths)
    checkpoint(c,pid,state='done',stage='Готово',problem=None)


def assemble(c,pid,row,root,paths):
    length = sum(x['seconds'] for x in row['scenes'])
    main = row['main_file']
    if not main:
        main = uuid4().hex+'.mp4'
        media.join(paths[1:],length,root/main)
        c.execute('UPDATE vis_video_projects SET main_file=%s WHERE project_id=%s',(main,pid))
    if not row['final_file']:
        final = uuid4().hex+'.mp4'
        media.join([paths[0],root/main],row['cover_seconds']+length,root/final)
        c.execute('UPDATE vis_video_projects SET final_file=%s WHERE project_id=%s',(final,pid))


def worker(shop,pid):
    from .platform_agents import AgentAlreadyStarted
    with db.connect() as c:
        c.execute("SELECT pg_advisory_lock(91310,%s)",(pid,))
        try:
            process(c,shop,pid)
        except Exception as exc:
            c.rollback()
            message = str(exc) if isinstance(exc,(VisualError,hf.HFServiceError)) else ('Не удалось завершить этап. Проверь доступ к исходнику или подключение провайдера.')
            if isinstance(exc, AgentAlreadyStarted):
                message = 'Предыдущий вызов ИИ не подтверждён сохранённым результатом. Автоматического повтора нет.'
            row = get(c,pid)
            if row and any(x.get('phase')=='submitting' for x in row['clips'].values()):
                message = 'Отправка не подтверждена. Проверь историю Higgsfield перед повтором.'
            checkpoint(c,pid,state='error',problem=message)
                                                                        


def kick(shop,pid):
    threading.Thread(target=worker,args=(shop,pid),daemon=True).start()


def recover():
    with db.connect() as c:
        for row in c.execute("""SELECT v.project_id,p.account_id FROM vis_video_projects v
                                JOIN vis_projects p ON p.id=v.project_id WHERE v.state IN ('running','preparing')""").fetchall():
            kick(row['account_id'],row['project_id'])
