"""Validate source provenance and rebuild the complete V7 requirement register."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]
FOLDER=ROOT/'docs/requirements'
SOURCE=FOLDER/'Felinema_Combined_Prompts_v7_No_Loss_Story_4K_AE_GitHub.txt'
EXPECTED='5a1c68dc2980df8b9c387ca0d1eba9e933c2f61a075546c824232a62a8597d60'
STATES={'not_started','in_progress','implemented_unverified','verified','partial','external_blocker'}


def source_range(item):
    raw=item.get('source_lines',item.get('source_range',item.get('source',{})))
    if isinstance(raw,list): return raw
    return [raw.get('start_line',raw.get('line_start',raw.get('start'))),raw.get('end_line',raw.get('line_end',raw.get('end')))]


def compact(value):
    if isinstance(value,str): return value
    if not value:return ''
    return json.dumps(value,ensure_ascii=False)


def main():
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest()==EXPECTED,'Original specification changed'
    lines=SOURCE.read_text(encoding='utf-8').splitlines()
    rows=[]
    for path in sorted(FOLDER.glob('audit-*.json')):
        raw=json.loads(path.read_text(encoding='utf-8'))
        for item in raw if isinstance(raw,list) else raw['requirements']:
            start,end=source_range(item)
            assert isinstance(start,int) and isinstance(end,int) and 1<=start<=end<=len(lines),(path.name,item.get('id'),start,end)
            assert item['requirement'].strip(),(path.name,item['id'],'empty requirement')
            assert item['status'] in STATES,(path.name,item['id'],item['status'])
            part='C' if start>=5660 else 'B' if start>=3054 else 'A' if start>=54 else 'INTRO'
            source_text='\n'.join(lines[start-1:end])
            row={**item,'part':part,'source_lines':[start,end],'source_text':source_text,'audit_file':path.relative_to(ROOT).as_posix(),
                 'validation':item.get('validation',item.get('validation_command','')),
                 'remaining':item.get('missing_work',item.get('missing_work_or_blockers',[]))}
            rows.append(row)
    assert len({r['id'] for r in rows})==len(rows),'Duplicate requirement ID'
    rows.sort(key=lambda r:(r['source_lines'][0],r['id']))
    uncovered=[];acceptance=[]
    for number,line in enumerate(lines,1):
        match=re.match(r'^((?:T|E|A|C|F|N)\d{2,3})[.\s]',line)
        if match:
            covered=[r['id'] for r in rows if r['source_lines'][0]<=number<=r['source_lines'][1]]
            if not covered:uncovered.append([number,match.group(1)])
            acceptance.append({'part':'C' if number>=5660 else 'B' if number>=3054 else 'A','source_id':match.group(1),'line':number,'requirements':covered})
    assert not uncovered,('Acceptance criteria absent',uncovered)
    counts=dict(Counter(r['status'] for r in rows))
    output={'source':SOURCE.relative_to(ROOT).as_posix(),'sha256':EXPECTED,'line_count':len(lines),'status_counts':counts,'acceptance_criteria':acceptance,'requirements':rows}
    (FOLDER/'requirements-index.json').write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    text=['# Felinema — реестр всех требований V7','',
          f'Источник: [полный неизменённый TXT]({SOURCE.relative_to(ROOT)}), {len(lines)} строк; SHA-256 `{EXPECTED}`. Все части A/B/C прочитаны; исходная нумерация сохранена. Текст ТЗ не изменялся.',
          '',f'В реестре **{len(rows)} отдельных записей**, включая **{len(acceptance)} пронумерованных критериев** с отдельным пространством имён каждой части. Связанные повторы сохранены. Это состояние продолжающейся разработки, не заявление о выполнении всего ТЗ.',
          '', 'Статусы: `not_started` — не начато; `in_progress` — в работе; `implemented_unverified` — реализовано, не проверено; `verified` — проверено только в указанной области; `partial` — частично; `external_blocker` — внешний блокер.',
          '', '| Статус | Записей |','| --- | --- |', *[f'| `{key}` | {value} |' for key,value in sorted(counts.items())],
          '', 'Полные исходные цитаты и структурированные доказательства: [requirements-index.json](docs/requirements/requirements-index.json). Исторические материалы, transport/mock, фактический local render, live API/AE и просмотр результатов не взаимозаменяемы. Контрольная точка: [PLANS.md](PLANS.md).',
          '', 'Регенерация и проверка полноты именованных критериев: `python scripts/build_tasks.py`. Скрипт проверяет неизменность TXT, уникальность ID, непустые требования, диапазоны источника и присутствие всех критериев; функциональную приёмку он не заменяет.','']
    current=None
    def cell(value):return compact(value).replace('|','\\|').replace('\n','<br>')
    for row in rows:
        if row['part']!=current:
            current=row['part'];text+=['',f'## Часть {current}','','| ID / источник | Требование | Состояние | Реализация / недостающее | Проверка | Доказательство |','| --- | --- | --- | --- | --- | --- |']
        start,end=row['source_lines']
        paths=', '.join(row.get('implementation_paths',[]))
        work=paths+'; '+compact(row['remaining'])+'; '+compact(row.get('blockers',[]))
        text.append('| '+ ' | '.join([cell(row['id'])+f' · L{start}–{end}',cell(row['requirement']),cell(row['status']),cell(work),cell(row['validation']),cell(row.get('evidence',[]))])+' |')
    (ROOT/'TASKS.md').write_text('\n'.join(text)+'\n',encoding='utf-8')
    print(json.dumps({'requirements':len(rows),'acceptance_criteria':len(acceptance),'status_counts':counts},ensure_ascii=False))


if __name__=='__main__':main()
