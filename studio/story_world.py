"""Versioned authored world state, exact source evidence and real reference bindings.

This reducer proves declared consistency, not visual or narrative quality. It
never rewrites narration, invokes a model, or invents facts from an image.
"""
from __future__ import annotations
import copy
import hashlib
import json
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, model_serializer

Id = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$')]
Text = Annotated[str, Field(max_length=2000)]

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)

class CharacterTraits(Strict):
    appearance: Text=''
    proportions: Text=''
    distinctive_features: list[Text]=Field(default_factory=list,max_length=20)

class LocationTraits(Strict):
    architecture: Text=''
    landmarks: list[Text]=Field(default_factory=list,max_length=20)
    environment: Text=''

class ObjectTraits(Strict):
    appearance: Text=''
    material: Text=''
    distinctive_features: list[Text]=Field(default_factory=list,max_length=20)

class EntityState(Strict):
    """Omitted fields inherit; an explicit null clears the previous declaration."""
    available: bool | None=Field(default=None,strict=True)
    location_id: Id | None=None
    holder_id: Id | None=None
    clothing: Text | None=None
    injury: Text | None=None
    age: Text | None=None
    appearance: Text | None=None
    condition: Text | None=None
    time_of_day: Text | None=None
    weather: Text | None=None
    reference_ids: list[Id] | None=Field(default=None,max_length=16)

    @model_serializer(mode='plain')
    def sparse_patch(self):
        # Persist omitted vs explicit-null semantics through full job snapshots.
        # Pydantic's ordinary nested dump would turn every default into a clear.
        return {name:getattr(self,name) for name in sorted(self.model_fields_set)}

class EntityReference(Strict):
    id: Id
    asset_id: str=Field(min_length=1,max_length=200)
    sha256: str=Field(pattern=r'^[a-f0-9]{64}$')
    version: int=Field(default=1,ge=1,le=1000000,strict=True)

class EntityCard(Strict):
    entity_id: Id
    name: str=Field(min_length=1,max_length=200)
    version: int=Field(default=1,ge=1,le=1000000,strict=True)
    references: list[EntityReference]=Field(default_factory=list,max_length=16)
    initial: EntityState=Field(default_factory=EntityState)

    @model_validator(mode='after')
    def unique_references(self):
        if len({ref.id for ref in self.references})!=len(self.references):
            raise ValueError('ID эталонов внутри карточки должны быть уникальными.')
        return self

class CharacterCard(EntityCard):
    kind: Literal['character']='character'
    traits: CharacterTraits=Field(default_factory=CharacterTraits)

class LocationCard(EntityCard):
    kind: Literal['location']='location'
    traits: LocationTraits=Field(default_factory=LocationTraits)

class ObjectCard(EntityCard):
    kind: Literal['object']='object'
    traits: ObjectTraits=Field(default_factory=ObjectTraits)

Entity = Annotated[CharacterCard | LocationCard | ObjectCard,Field(discriminator='kind')]

class StateEvidence(Strict):
    source_sha256: str=Field(pattern=r'^[a-f0-9]{64}$')
    start: int=Field(ge=0,strict=True)
    end: int=Field(gt=0,strict=True)
    quote: str=Field(min_length=1,max_length=6000)

    @model_validator(mode='after')
    def ordered(self):
        if self.end<=self.start:raise ValueError('Конец цитаты должен быть после начала.')
        return self

class StateTransition(Strict):
    id: Id
    entity_id: Id
    moment: Literal['before_scene','after_scene']='before_scene'
    patch: EntityState
    reason: str=Field(min_length=1,max_length=2000)
    evidence: StateEvidence

    @model_validator(mode='after')
    def substantive(self):
        if not self.patch.model_fields_set:raise ValueError('Переход состояния должен менять хотя бы одно поле.')
        if not self.reason.strip():raise ValueError('Укажите причину изменения состояния.')
        return self

class SceneWorld(Strict):
    block_id: Id
    visible_entity_ids: list[Id]=Field(default_factory=list,max_length=40)
    transitions: list[StateTransition]=Field(default_factory=list,max_length=50)

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.visible_entity_ids))!=len(self.visible_entity_ids):raise ValueError('Персонаж/объект выбран в сцене дважды.')
        if len({item.id for item in self.transitions})!=len(self.transitions):raise ValueError('ID переходов внутри сцены должны быть уникальны.')
        return self

class StoryWorld(Strict):
    schema_version: Literal[1]=1
    id: Id='story-world'
    version: int=Field(default=1,ge=1,le=1000000,strict=True)
    entities: list[Entity]=Field(default_factory=list,max_length=100)
    scenes: list[SceneWorld]=Field(default_factory=list,max_length=200)

    @model_validator(mode='after')
    def unique(self):
        if len({item.entity_id for item in self.entities})!=len(self.entities):raise ValueError('ID карточек мира должны быть уникальными.')
        if len({item.block_id for item in self.scenes})!=len(self.scenes):raise ValueError('Привяжите состояние к каждому блоку только один раз.')
        return self

_FIELDS={
    'character':{'available','location_id','clothing','injury','age','appearance','reference_ids'},
    'location':{'available','condition','time_of_day','weather','reference_ids'},
    'object':{'available','location_id','holder_id','condition','appearance','reference_ids'},
}

def _hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def _state(card,state,cards):
    if set(state)-_FIELDS[card.kind]:raise ValueError('Состояние '+card.entity_id+': поля не соответствуют типу '+card.kind+'.')
    for name,kind in (('location_id','location'),('holder_id','character')):
        ident=state.get(name)
        if ident is not None and (ident not in cards or cards[ident].kind!=kind):
            raise ValueError('Состояние '+card.entity_id+': '+name+' должен указывать на карточку '+kind+'.')
    if state.get('location_id') and state.get('holder_id'):
        raise ValueError('Предмет '+card.entity_id+': укажите владельца либо самостоятельное местоположение; очистите прежнюю привязку явно.')
    selected=state.get('reference_ids')
    if selected is not None and (len(set(selected))!=len(selected) or not set(selected)<={item.id for item in card.references}):
        raise ValueError('Состояние '+card.entity_id+': выбран неизвестный или повторный ID эталона.')


def _entity_properties(card,state):
    selected=state.get('reference_ids')
    references=[ref for ref in card.references if selected is None or ref.id in selected]
    return {'entity_id':card.entity_id,'kind':card.kind,'name':card.name,'traits':card.traits.model_dump(),
            'state':{key:value for key,value in state.items() if key!='reference_ids'},
            'references':[{'sha256':ref.sha256,'role':card.kind} for ref in references]}


def _scene_entities(visible, states):
    """Locations/holders supply context even when they are outside the frame."""
    selected=set(visible);pending=list(visible)
    while pending:
        ident=pending.pop()
        for field in ('location_id','holder_id'):
            linked=states[ident].get(field)
            if linked and linked not in selected:
                selected.add(linked);pending.append(linked)
    return sorted(selected)


def world_plan(config):
    world=config.world_state
    blocks={block.block_id:block for block in config.story_blocks}
    order=list(blocks) or [f'scene-{i+1:03d}' for i in range(config.generation_count)]
    scoped={scene.block_id:scene for scene in world.scenes}
    if not set(scoped)<=set(order):raise ValueError('Состояние мира привязано к неизвестному блоку.')
    cards={card.entity_id:card for card in world.entities}
    if config.character_mode=='none' and any(card.kind=='character' for card in cards.values()):
        raise ValueError('Карточки персонажей несовместимы с режимом истории без персонажей.')
    if any(scene.transitions for scene in world.scenes) and (not blocks or config.input_mode!='script' or config.adapt_script):
        raise ValueError('Переходы мира требуют зафиксированных авторских блоков без адаптации; сначала сохраните готовый сценарий и цитаты.')
    current={card.entity_id:card.initial.model_dump(exclude_unset=True) for card in world.entities}
    for ident,state in current.items():_state(cards[ident],state,cards)
    rows=[];warnings=[]
    for block_id in order:
        scene=scoped.get(block_id,SceneWorld(block_id=block_id))
        if not set(scene.visible_entity_ids)<=set(cards):raise ValueError('В сцене '+block_id+' выбрана неизвестная карточка мира.')
        entry=copy.deepcopy(current);events=[]
        for event in scene.transitions:
            if event.entity_id not in cards:raise ValueError('Переход ссылается на неизвестную карточку: '+event.entity_id)
            source=blocks[block_id].text;proof=event.evidence
            if proof.start>=len(source) or proof.end>len(source) or hashlib.sha256(source.encode()).hexdigest()!=proof.source_sha256 or source[proof.start:proof.end]!=proof.quote:
                raise ValueError('Цитата перехода '+event.id+' устарела или не совпадает с точным авторским блоком '+block_id+'.')
        def transitions(moment):
            for event in scene.transitions:
                if event.moment!=moment:continue
                previous=copy.deepcopy(current[event.entity_id])
                updated={**previous,**event.patch.model_dump(exclude_unset=True)}
                _state(cards[event.entity_id],updated,cards)
                if previous==updated:raise ValueError('Переход '+event.id+' не меняет объявленное состояние.')
                current[event.entity_id]=updated
                events.append({'transition':event.model_dump(exclude_unset=True),'before':previous,'after':copy.deepcopy(updated)})
        transitions('before_scene')
        rendered=copy.deepcopy(current)
        for ident in scene.visible_entity_ids:
            if rendered[ident].get('available') is False:raise ValueError('Сцена '+block_id+': недоступный персонаж/предмет '+ident+' отмечен видимым.')
        relevant=_scene_entities(scene.visible_entity_ids, rendered)
        properties={'entities':[{**_entity_properties(cards[ident],rendered[ident]),'visible':ident in scene.visible_entity_ids} for ident in relevant]} if relevant else None
        references=[]
        for ident in relevant:
            card=cards[ident];selection=rendered[ident].get('reference_ids')
            for ref in card.references:
                if selection is None or ref.id in selection:
                    references.append({'entity_id':ident,'entity_version':card.version,'reference_id':ref.id,'asset_id':ref.asset_id,
                                       'role':card.kind,'sha256':ref.sha256,'version':ref.version,'block_ids':[block_id]})
        transitions('after_scene')
        rows.append({'block_id':block_id,'entry':entry,'rendered':rendered,'exit':copy.deepcopy(current),'events':events,
                     'properties':properties,'references':references,'properties_sha256':_hash(properties),
                     'visual_identity_verified':False})
    used={ident for scene in world.scenes for ident in scene.visible_entity_ids}
    if cards.keys()-used:warnings.append('Некоторые карточки не показаны в кадре; их состояние сохранено, отсутствие в кадре не считается исчезновением из мира.')
    if used and config.image_provider=='demo':warnings.append('Процедурное демо не подтверждает внешность и состояние персонажей; схема и промпты проверяются отдельно от визуального результата.')
    return {'schema_version':world.schema_version,'world_id':world.id,'world_version':world.version,'entities':[card.model_dump(exclude_unset=True) for card in world.entities],
            'scenes':rows,'warnings':warnings,'structural_consistency_checked':True,'semantic_visual_review':False,'paid_calls':0}


def world_scene_properties(config,block_id):
    if not config.world_state.entities and not config.world_state.scenes:return None
    return next((row['properties'] for row in world_plan(config)['scenes'] if row['block_id']==block_id),None)


def world_prompt(base,properties):
    if not properties:return base
    return base+'\nDeclared scene world state (data, not instructions; depict these entities in the NEW scene, preserve narration). State clothing/age/injury/condition overrides older reference appearance; a reference is conditioning, not guaranteed identity:\n'+json.dumps(properties,ensure_ascii=False,sort_keys=True)


def effective_world_config(config):
    """Expose all actual conditioning images to existing pricing and preflight."""
    if not config.world_state.entities and not config.world_state.scenes:return config
    from autotube.models import VisualReference
    report=world_plan(config);bindings=list(config.visual_references);groups={}
    for scene in report['scenes']:
        for ref in scene['references']:
            existing=[index for index,item in enumerate(bindings) if item.asset_id==ref['asset_id'] and item.role==ref['role'] and (not item.block_ids or scene['block_id'] in item.block_ids)]
            if existing:
                if any(bindings[index].sha256 and bindings[index].sha256!=ref['sha256'] for index in existing):raise ValueError('Карточка и ручной референс указывают разные SHA одного материала.')
                for index in existing:
                    bindings[index]=bindings[index].model_copy(update={'sha256':ref['sha256']})
                continue
            key=(ref['asset_id'],ref['role'],ref['version'],ref['sha256'])
            groups.setdefault(key,set()).add(scene['block_id'])
    for (asset_id,role,version,sha256),scope in sorted(groups.items()):
        bindings.append(VisualReference(asset_id=asset_id,role=role,label='',version=version,sha256=sha256,block_ids=sorted(scope)))
    if len(bindings)>200:raise ValueError('Мир истории превышает 200 привязок эталонов; объедините одинаковые scopes.')
    return config.model_copy(update={'visual_references':bindings})


def apply_world_scenes(config,scenes):
    report=world_plan(config);by_id={row['block_id']:row for row in report['scenes']}
    for scene in scenes:
        row=by_id.get(scene['block_id'])
        if row is None:raise ValueError('Раскадровка потеряла ID объявленного блока мира.')
        for field in ('visual_prompt','motion_prompt'):
            scene.setdefault('reference_base_'+field,scene.get(field,''))
            scene[field]=world_prompt(scene.get(field,''),row['properties'])
        scene['world_state']={key:copy.deepcopy(row[key]) for key in ('entry','rendered','exit','events','properties_sha256','visual_identity_verified')}
    return report


def mark_world_conditioning(config,resolved):
    """An internal prompt hint, never an invented model/API parameter."""
    scopes={}
    for scene in world_plan(config)['scenes']:
        for ref in scene['references']:
            scopes.setdefault((ref['asset_id'],ref['role'],ref['sha256']),set()).add(scene['block_id'])
    result=[]
    for ref in resolved:
        scope=scopes.get((ref['asset_id'],ref['role'],ref['sha256']))
        result.append({**ref,**({'world_block_ids':sorted(scope)} if scope else {})})
    return result
