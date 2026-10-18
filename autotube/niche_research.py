"""Bounded official YouTube research with provenance, expiry and no invented metrics."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import re
import statistics
import uuid
from pathlib import Path

import httpx

from .publisher import API, PublicationBlocked


class NicheResearch:
    def __init__(self,service):
        self.service=service
        with service.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS niche_research(id TEXT PRIMARY KEY,channel TEXT NOT NULL,observed TEXT NOT NULL,expires TEXT NOT NULL,report TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS niche_research_refresh(channel TEXT PRIMARY KEY,next_attempt TEXT NOT NULL,diagnostic TEXT NOT NULL)')

    def ensure_automatic(self, channel_id):
        """Refresh explicitly selected read-only evidence before automatic course choice.

        An active course is never changed here. Existing candidate approval does
        not call this path. Failures have a durable cooldown so scheduler ticks
        cannot repeatedly consume an upstream quota.
        """
        _, channel = self.service.channel_config(channel_id)
        settings = channel.niche
        if settings.research_mode == 'off':
            return None
        if settings.proposal_method != 'api':
            raise ValueError('Автоматическое применение исследования требует выбранного API-сценариста; локальная гипотеза не является анализом рынка')
        from filelock import FileLock, Timeout
        directory = Path(self.service.data_dir) / 'autotube' / 'research-locks'
        directory.mkdir(parents=True, exist_ok=True)
        # The channel identifier has already passed Channel validation.
        lock = FileLock(str(directory / (channel_id + '.lock')))
        try:
            lock.acquire(timeout=0)
        except Timeout:
            raise PublicationBlocked('Исследование этого канала уже выполняется; следующий проход использует сохранённый результат') from None
        try:
            now = datetime.now(timezone.utc)
            language = channel.language.split('-')[0].lower()
            report = self.latest(channel_id)
            scope = getattr(settings,'research_scope','sample')
            matches_scope = report and report.get('research_scope','sample') == scope
            if matches_scope and scope == 'discovery':
                options = report.get('discovery_options',{})
                matches_scope = (report.get('selection_ready') and options.get('max_queries') == settings.research_max_queries
                                 and options.get('max_quota_units') == settings.research_max_quota_units)
            if matches_scope and report.get('items') and report.get('query') == '' and report.get('region') == settings.research_region and report.get('language') == language:
                observed = datetime.fromisoformat(report['observed_at'])
                if now - observed < timedelta(hours=settings.research_refresh_hours):
                    return report
            with self.service.db() as db:
                waiting = db.execute('SELECT next_attempt,diagnostic FROM niche_research_refresh WHERE channel=?', (channel_id,)).fetchone()
            if waiting and waiting['next_attempt'] > now.isoformat():
                raise PublicationBlocked('Исследование ожидает повторной проверки до ' + waiting['next_attempt'] + ': ' + waiting['diagnostic'])
            # Persist before requesting: a process crash also cannot create a
            # quota-consuming loop. This is not a provider billing reservation.
            due = (now + timedelta(hours=1)).isoformat()
            with self.service.db() as db:
                db.execute('INSERT INTO niche_research_refresh VALUES(?,?,?) ON CONFLICT(channel) DO UPDATE SET next_attempt=excluded.next_attempt,diagnostic=excluded.diagnostic',
                    (channel_id, due, 'Предыдущий запрос ещё не подтверждён'))
            try:
                if scope == 'discovery':
                    from .niche_discovery import NicheDiscovery
                    result = NicheDiscovery(self.service).run(channel_id, request_id=str(uuid.uuid4()), region=settings.research_region,
                        language=language, max_queries=settings.research_max_queries, max_quota_units=settings.research_max_quota_units)
                    report = result['report']
                    if not report or not report.get('selection_ready'):
                        raise PublicationBlocked('Исследование сохранено, но свежих независимых примеров недостаточно для автоматического выбора')
                else:
                    report = self.collect(channel_id, region=settings.research_region, language=language)
                if not report['items']:
                    raise PublicationBlocked('YouTube не вернул актуальных примеров; автоматический выбор по свежим данным остановлен')
            except (ValueError, RuntimeError):
                with self.service.db() as db:
                    db.execute('UPDATE niche_research_refresh SET diagnostic=? WHERE channel=?',
                        ('Нет подтверждённых свежих данных; проверьте OAuth, сеть и квоту YouTube', channel_id))
                raise
            with self.service.db() as db:
                db.execute('DELETE FROM niche_research_refresh WHERE channel=?', (channel_id,))
            return report
        finally:
            lock.release()

    def latest(self,channel_id):
        self.service.channel_config(channel_id)
        now=datetime.now(timezone.utc).isoformat()
        with self.service.db() as db:
            # Public API observations have a bounded lifetime; expired copies
            # must not become fictional evidence of present demand.
            db.execute('DELETE FROM niche_research WHERE expires<?',(now,))
            row=db.execute('SELECT report FROM niche_research WHERE channel=? ORDER BY observed DESC LIMIT 1',(channel_id,)).fetchone()
        return json.loads(row['report']) if row else None

    def for_proposal(self, channel_id):
        """Use saved matching evidence; a manual proposal never starts research."""
        _, channel = self.service.channel_config(channel_id)
        settings = channel.niche
        report = self.latest(channel_id)
        # "off" disables automatic refresh, not an explicitly collected report.
        # Every report actually sent to the editor must match the current setup.
        if report is None and settings.research_mode != 'youtube':
            return None
        matching = bool(report and report.get('items')
                        and report.get('region') == settings.research_region
                        and report.get('language') == channel.language.split('-')[0].lower()
                        and report.get('research_scope', 'sample') == settings.research_scope)
        if matching:
            observed = datetime.fromisoformat(report['observed_at'])
            age = datetime.now(timezone.utc) - observed
            matching = timedelta() <= age < timedelta(hours=settings.research_refresh_hours)
        if matching and settings.research_scope == 'discovery':
            options = report.get('discovery_options', {})
            matching = (options.get('max_queries') == settings.research_max_queries
                        and options.get('max_quota_units') == settings.research_max_quota_units)
        if not matching:
            raise ValueError('Для выбора по данным YouTube нужны свежие наблюдения с текущими регионом, языком и глубиной поиска. '
                             'В разделе «Исследование по данным YouTube» получите примеры или исследуйте темы, затем повторите предложение. '
                             'Модель не вызвана; исследование автоматически не запускалось.')
        return report

    def collect(self,channel_id,*,query='',region='US',language='en',max_results=12,_request_budget=None,_save=True):
        if not isinstance(query,str) or len(query)>200:raise ValueError('Поисковый запрос должен быть строкой до 200 символов')
        if not isinstance(region,str) or not re.fullmatch('[A-Z]{2}',region):raise ValueError('Нужен двухбуквенный регион YouTube')
        if not isinstance(language,str) or not re.fullmatch('[a-z]{2,3}',language):raise ValueError('Нужен код языка из 2–3 букв')
        if type(max_results) is not int or not 1<=max_results<=25:raise ValueError('Выберите 1–25 результатов')
        _,channel=self.service.channel_config(channel_id)
        if not channel.youtube_channel_id:raise PublicationBlocked('Подключите реальный YouTube-канал для read-only исследования')
        publisher=self.service.publisher_for(channel)
        try:
            token=publisher._token(channel_id,channel.youtube_channel_id)
        except httpx.HTTPError:
            raise PublicationBlocked('Не удалось проверить OAuth YouTube из-за ошибки сети; исследование не запущено') from None
        headers={'Authorization':'Bearer '+token}
        calls=[]
        def fetch(resource,params):
            # Exactly one chart request, or search + detail, no uncontrolled paging.
            try:
                response=publisher.client.get(API+'/'+resource,params=params,headers=headers)
            except httpx.HTTPError:
                raise PublicationBlocked('Сетевая ошибка YouTube research; частичный результат не сохранён') from None
            calls.append({'resource':resource,'parameters':params,'http_status':response.status_code})
            if response.status_code!=200:raise PublicationBlocked(f'YouTube research: HTTP {response.status_code}; запросы остановлены, публикация не выполнялась')
            try:
                data=response.json()
            except ValueError:
                raise ValueError('YouTube Data API вернул некорректный JSON; результат не сохранён') from None
            if (not isinstance(data,dict) or not isinstance(data.get('items'),list)
                or len(data['items'])>max_results or any(not isinstance(item,dict) for item in data['items'])):
                raise ValueError('Неизвестный или превышающий лимит ответ YouTube Data API')
            return data['items']
        def request(resource,params):
            if _request_budget is not None:
                return _request_budget.request(resource,params,lambda:fetch(resource,params))
            return fetch(resource,params)
        if query.strip():
            results=request('search',{'part':'snippet','type':'video','q':query,'regionCode':region,'relevanceLanguage':language,'maxResults':max_results,'order':'relevance'})
            ids=[r.get('id',{}).get('videoId') for r in results if isinstance(r.get('id'),dict)]
            ids=[ident for ident in ids if isinstance(ident,str) and re.fullmatch('[A-Za-z0-9_-]{11}',ident)]
            ids=list(dict.fromkeys(ids))
            items=request('videos',{'part':'snippet,contentDetails,statistics','id':','.join(ids),'maxResults':max_results}) if ids else []
        else:
            items=request('videos',{'part':'snippet,contentDetails,statistics','chart':'mostPopular','regionCode':region,'maxResults':max_results})
        now=(datetime.fromisoformat(_request_budget.last_observed_at)
             if _request_budget is not None and _request_budget.last_observed_at else datetime.now(timezone.utc))
        evidence=[]
        for item in items:
            ident=item.get('id','');snippet=item.get('snippet',{});stats=item.get('statistics',{})
            details=item.get('contentDetails',{})
            if not isinstance(ident,str) or not re.fullmatch('[A-Za-z0-9_-]{11}',ident):continue
            if query.strip() and ident not in ids:raise ValueError('YouTube вернул видео вне запрошенного набора; результат не сохранён')
            if not all(isinstance(value,dict) for value in (snippet,stats,details)):
                raise ValueError('Повреждённая запись YouTube Data API; результат не сохранён')
            counters={}
            for name in ['viewCount','likeCount','commentCount']:
                raw=stats.get(name)
                if isinstance(raw,(str,int)) and str(raw).isdigit():counters[name]=int(raw)
            evidence.append({'video_id':ident,'url':'https://www.youtube.com/watch?v='+ident,
                 'channel_id':str(snippet.get('channelId',''))[:100],'title':str(snippet.get('title',''))[:300],
                 'published_at':snippet.get('publishedAt'),'observed_at':now.isoformat(),
                 'language':snippet.get('defaultAudioLanguage',snippet.get('defaultLanguage','unknown')),
                 'duration_iso8601':details.get('duration'),
                 'statistics':counters,'faceless':'unknown','format':'unknown',
                 'inferences':[],'limitations':['Title/thumbnail/duration do not establish faceless, Shorts status, factual quality, monetization or ownership.']})
        report={'id':uuid.uuid4().hex,'channel_id':channel_id,'source':'youtube_data_api','observed_at':now.isoformat(),
                'expires_at':(now+timedelta(days=7)).isoformat(),'query':query,'region':region,'language':language,
                'requests':calls,'items':evidence,'derived_metrics_enabled':False,
                'selection_basis':'YouTube search relevance' if query.strip() else 'YouTube mostPopular chart; no user niche needed',
                'limitations':['Официальные публичные наблюдения, не гарантия перспективности или дохода.',
                    'Производные рейтинги YouTube выключены до проверки применимых Developer Policies; raw viewCount не равен скорости роста.',
                    'Нет CTR, retention, дохода конкурентов или уверенного faceless/Shorts распознавания.',
                    'Реальный переход к оригинальному выпуску требует разрешённого сценариста, production profile и бюджета.']}
        if _save:
            with self.service.db() as db:
                db.execute('INSERT INTO niche_research VALUES(?,?,?,?,?)',(report['id'],channel_id,report['observed_at'],report['expires_at'],json.dumps(report,ensure_ascii=False)))
        return report


def authorized_anomalies(observations,*,as_of,derivatives_permitted=False):
    """Engineering baseline for a separately authorized dataset, never YouTube raw data.

    Historical cutoffs avoid future leakage. Sparse groups stay unknown; one
    observation cannot supply measured velocity or acceleration.
    """
    if not derivatives_permitted:raise ValueError('Нет подтверждённого разрешения на производную аналитику данных')
    cutoff=datetime.fromisoformat(as_of.replace('Z','+00:00'))
    if cutoff.tzinfo is None:raise ValueError('as_of должен включать timezone')
    by_video={}
    for raw in observations:
        if raw.get('source')=='youtube_data_api':raise ValueError('Производные метрики YouTube здесь запрещены до отдельной проверки политики')
        observed=datetime.fromisoformat(raw['observed_at'].replace('Z','+00:00'))
        published=datetime.fromisoformat(raw['published_at'].replace('Z','+00:00'))
        if observed.tzinfo is None or published.tzinfo is None:raise ValueError('Наблюдения должны включать timezone')
        views=raw['views']
        if type(views) is not int or views<0:raise ValueError('Просмотры должны быть неотрицательным целым')
        if observed>cutoff or observed<published:continue
        by_video.setdefault(raw['video_id'],[]).append({**raw,'_observed':observed,'_published':published})
    current=[]
    for ident,series in by_video.items():
        series.sort(key=lambda x:x['_observed']);last=series[-1]
        age=max(0,(last['_observed']-last['_published']).total_seconds()/86400)
        velocity=None
        if len(series)>1:
            previous=series[-2];hours=(last['_observed']-previous['_observed']).total_seconds()/3600
            if hours>0 and last['views']>=previous['views']:velocity=(last['views']-previous['views'])/hours
        current.append({'video_id':ident,'channel_id':last.get('channel_id'),'views':last['views'],'age_days':age,
                        'format':last.get('format','unknown'),'language':last.get('language','unknown'),
                        'velocity_views_per_hour':velocity,'age_group':int(math.log2(max(1,age))),
                        'score':None,'confidence':'insufficient_data','baseline_count':0})
    for row in current:
        peers=[x for x in current if x['video_id']!=row['video_id'] and x['format']==row['format'] and x['language']==row['language'] and x['age_group']==row['age_group']]
        row['baseline_count']=len(peers)
        if len(peers)>=5 and row['format']!='unknown' and row['language']!='unknown':
            baseline=statistics.median(x['views'] for x in peers)
            row['score']=(row['views']+1)/(baseline+1)
            row['confidence']='limited_age_group_baseline'
            row['baseline_views']=baseline
        row['limitations']=['Engineering age/format/language baseline, not platform score or forecast; channel-size confounding remains.']
    return current
