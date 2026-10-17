"""Synthetic semantic replies for unrelated workflow tests, never live-quality proof."""
import json


def novelty_reply(prompt):
    if not prompt.startswith('Return ONLY JSON matching '):return None
    data=json.loads(prompt.split('\n')[-1])
    if 'script' in data:
        return {'canonical':{'summary_en':data['script'][:2000],'events_en':['A causal event begins.','The complete story resolves.'],'ending_en':data['script'][-2000:]},'covered_source_sha256':data['source_sha256']}
    if 'prior_plots' in data:
        return {'distinct':True,'covered_episode_ids':[row['episode_id'] for row in data['prior_plots']],'duplicate_episode_id':None,'reason':'Synthetic fixture: distinct plot.'}
    raise AssertionError('Unknown novelty contract')
