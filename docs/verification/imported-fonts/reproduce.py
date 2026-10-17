"""Record actual imported-font preview PNGs; usable on the old Git archive too."""
import base64
import hashlib
import json
from pathlib import Path
import sys
from fastapi.testclient import TestClient
from studio.api import create_app

folder=Path(sys.argv[1]);folder.mkdir(parents=True,exist_ok=True)
font=Path(__file__).with_name('fixture.ttf')
with TestClient(create_app(folder/'data')) as client:
    response=client.post('/api/assets',headers={'X-Felinema':'1'},files={'file':('fixture.ttf',font.read_bytes(),'font/ttf')})
    response.raise_for_status();asset=response.json()['assets'][0]
    rows=[]
    for index,text in enumerate(['猫回家','灯照路']):
        response=client.post('/api/subtitles/preview',headers={'X-Felinema':'1'},json={'text':text,'config':{'font_asset':asset['id'],'animation':'none','outline':0,'shadow':0,'size':72},'format':'16:9','resolution':720})
        response.raise_for_status();raw=base64.b64decode(response.json()['image'].split(',',1)[1])
        (folder/f'preview-{index}.png').write_bytes(raw)
        rows.append({'text':text,'sha256':hashlib.sha256(raw).hexdigest()})
    (folder/'reproduction.json').write_text(json.dumps({'font_sha256':asset['hash'],'previews':rows,'identical':rows[0]['sha256']==rows[1]['sha256']},ensure_ascii=False,indent=2)+'\n')
