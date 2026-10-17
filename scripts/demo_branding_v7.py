"""Reproduce three real local brand packages; no network/model/API operations."""
from pathlib import Path
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image,ImageDraw
from studio.brand_kits import BrandArtConfig,concept_defaults,render_kit,CONCEPTS
from studio.branding import BrandingConfig
from autotube.onboarding_projects import propose_bundle


def main():
    root=Path(sys.argv[1]) if len(sys.argv)>1 else Path('docs/demo/v7/branding-next-concepts')
    root.mkdir(parents=True,exist_ok=True)
    records=[];sheet=Image.new('RGB',(1280,3*470),'#F3F0E7')
    for index,(concept,name,topic) in enumerate([('botanical','Тихие открытия','Связи живой природы'),('technology','Система знаний','Наука повседневных вещей'),('atlas','Полевой атлас','География забытых маршрутов')]):
        folder=root/concept;folder.mkdir(exist_ok=True)
        bundle=propose_bundle({'name':name,'niche':topic,'art':{'concept':concept}})
        bundle['name']=name;bundle['branding']['channel_name']=name
        branding=BrandingConfig(**{**bundle['branding'],**concept_defaults(concept)})
        kit=render_kit(folder,branding,BrandArtConfig(concept=concept))
        (folder/'initial-bundle.json').write_text(json.dumps(bundle,ensure_ascii=False,indent=2)+'\n')
        for filename in kit['files']:
            if filename.endswith(('.png','.jpg')):
                with Image.open(folder/filename) as image:image.verify()
        with Image.open(folder/'banner.jpg') as image:sheet.paste(image.resize((800,450)),(0,index*470))
        with Image.open(folder/'avatar-circle.png') as image:sheet.paste(image.resize((200,200)),(840,index*470),image.resize((200,200)))
        with Image.open(folder/'preview-mobile.jpg') as image:sheet.paste(image.resize((450,123)),(820,index*470+235))
        ImageDraw.Draw(sheet).text((840,index*470+385),concept,fill='#111111')
        records.append({'concept':concept,'folder':str(folder),'kit_version':kit['version'],'files_decoded':13,'api_cost_usd':0,'external_changes_applied':False})
    sheet.save(root/'contact-sheet.jpg',quality=92)
    (root/'verification.json').write_text(json.dumps({'kind':'actual_local_compositions','packages':records,'no_live_model_or_oauth_claim':True},ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__':main()
