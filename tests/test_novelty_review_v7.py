"""Bounded model-contract fixtures; model accuracy is not inferred from mocks."""
import json
from types import SimpleNamespace
import pytest
from autotube.novelty_catalog import connect,NoveltyIncomplete
from autotube.novelty_review import review_and_reserve,accepted_review
from test_novelty_catalog_v7 import reservation


def ctx(path,job='review-job'):return SimpleNamespace(data_dir=path,job_id=job)

def invoke_fixture(calls,*,duplicate=None,mutate=None,omit_last=False):
    def invoke(prompt,stage):
        data=json.loads(prompt.split('\n')[-1]);calls.append((stage,data))
        if 'script' in data:
            return {'canonical':{'summary_en':'A clockmaker returned the last lost letter.','events_en':['A clock was repaired.','Its hidden letter returned to the owner.'],'ending_en':'The lost letter returned to its owner.'},'covered_source_sha256':data['source_sha256']}
        ids=[row['episode_id'] for row in data['prior_plots']]
        if mutate:mutate()
        return {'distinct':duplicate not in ids,'covered_episode_ids':ids[:-1] if omit_last else ids,'duplicate_episode_id':duplicate if duplicate in ids else None,'reason':'Synthetic comparison fixture only.'}
    return invoke


def review(path,invoke,**changes):
    return review_and_reserve(path,'candidate','new-channel','New plot','Complete candidate narration, including its last ending.',ctx=ctx(path),profile={'provider':'local_model','model':'synthetic'},unit_quote={'estimated_usd':0.,'errors':[]},invoke=invoke,budget_usd=2,**changes)


def test_oldest_record_beyond_last40_can_reject_translated_plot(tmp_path):
    with connect(tmp_path) as db:
        for i in range(81):reservation(db,f'prior-{i:03d}')
    calls=[]
    with pytest.raises(NoveltyIncomplete,match='retelling'):review(tmp_path,invoke_fixture(calls,duplicate='prior-000'))
    assert len(calls)==2 and calls[1][1]['prior_plots'][0]['episode_id']=='prior-000'
    assert accepted_review(tmp_path,'candidate','new-channel','Complete candidate narration, including its last ending.') is None
    with pytest.raises(NoveltyIncomplete,match='retelling'):review(tmp_path,lambda *a:pytest.fail('Negative review must stay cached, not auto-repair'))


def test_all_pages_complete_exact_source_restart_and_no_loose_file_authority(tmp_path):
    with connect(tmp_path) as db:
        for i in range(81):reservation(db,f'prior-{i:03d}')
    old=tmp_path/'autotube'/'episodes'/'candidate';old.mkdir(parents=True)
    (old/'originality-semantic.json').write_text('{"distinct":true}')
    calls=[];result=review(tmp_path,invoke_fixture(calls))
    assert len(calls)==4 and result['comparison_count']==81
    assert [i for row in result['decisions'] for i in row['covered_episode_ids']]==[f'prior-{i:03d}' for i in range(81)]
    with connect(tmp_path) as db:reservation(db,'later-episode',channel='another')
    cached=review(tmp_path,lambda *a:pytest.fail('The same accepted owned episode resumes unchanged'))
    assert cached['cache_hit'] and cached['source_sha256']==result['source_sha256']
    assert accepted_review(tmp_path,'candidate','new-channel','Changed narration') is None
    assert accepted_review(tmp_path,'candidate','other-channel','Complete candidate narration, including its last ending.') is None


def test_incomplete_last_page_never_becomes_owned_acceptance(tmp_path):
    with connect(tmp_path) as db:reservation(db,'last')
    calls=[]
    with pytest.raises(NoveltyIncomplete,match='every owned episode'):review(tmp_path,invoke_fixture(calls,omit_last=True))
    with connect(tmp_path) as db:assert db.execute("SELECT 1 FROM semantic_plots WHERE episode='candidate'").fetchone() is None


def test_catalog_race_compares_added_owned_story_before_atomic_acceptance(tmp_path):
    with connect(tmp_path) as db:reservation(db,'first')
    added=[False]
    def race():
        if added[0]:return
        added[0]=True
        with connect(tmp_path) as db:reservation(db,'concurrent',channel='other')
    calls=[]
    with pytest.raises(NoveltyIncomplete,match='retelling'):review(tmp_path,invoke_fixture(calls,duplicate='concurrent',mutate=race))
    assert len([item for item in calls if 'script' in item[1]])==1
    assert len(calls)==3


def test_all_pass_quote_insufficient_before_first_model_call(tmp_path):
    with connect(tmp_path) as db:
        for i in range(81):reservation(db,f'prior-{i:03d}')
    with pytest.raises(NoveltyIncomplete,match='ALL remaining'):
        review_and_reserve(tmp_path,'candidate','a','Topic','A complete candidate.',ctx=ctx(tmp_path),profile={'provider':'openai','model':'synthetic'},unit_quote={'estimated_usd':.1,'errors':[]},invoke=lambda *a:pytest.fail('No initial POST without all4pass budget'),budget_usd=.39)


def test_channel_binding_is_rechecked_atomically_before_acceptance(tmp_path):
    calls=[];fixture=invoke_fixture(calls)
    def race(prompt,stage):
        response=fixture(prompt,stage)
        with connect(tmp_path) as db:reservation(db,'candidate',channel='other-channel')
        return response
    with pytest.raises(NoveltyIncomplete,match='another channel'):review(tmp_path,race)
    with connect(tmp_path) as db:
        assert db.execute("SELECT channel FROM story_reservations WHERE episode='candidate'").fetchone()[0]=='other-channel'
        assert db.execute("SELECT COUNT(*) FROM semantic_plots WHERE episode='candidate'").fetchone()[0]==0


def _concurrent_owned_review(path,ident,barrier,results):
    """Separate processes/SQLite connections, no shared Python catalog lock."""
    from novelty_fixture import novelty_reply
    def invoke(prompt,stage):
        data=json.loads(prompt.split('\n')[-1]);result=novelty_reply(prompt)
        if 'script' in data:barrier.wait(timeout=20)
        else:result.update(distinct=False,duplicate_episode_id=data['prior_plots'][0]['episode_id'],reason='Synthetic fixture sees the same causal plot reserved concurrently.')
        return result
    try:
        review_and_reserve(path,ident,ident,'Shared topic','The identical full causal story and final ending.',
            ctx=ctx(path,'job-'+ident),profile={'provider':'local_model','model':'synthetic'},unit_quote={'estimated_usd':0.,'errors':[]},invoke=invoke,budget_usd=2)
        results.put((ident,'accepted'))
    except NoveltyIncomplete as exc:results.put((ident,str(exc)))


def test_two_processes_cannot_accept_same_plot_from_same_empty_snapshot(tmp_path):
    import multiprocessing
    with connect(tmp_path):pass
    context=multiprocessing.get_context('spawn')
    barrier=context.Barrier(2);results=context.Queue()
    processes=[context.Process(target=_concurrent_owned_review,args=(tmp_path,ident,barrier,results)) for ident in ('first','second')]
    for process in processes:process.start()
    try:
        answers=[results.get(timeout=30),results.get(timeout=30)]
        for process in processes:process.join(timeout=5)
        assert all(process.exitcode==0 for process in processes)
        assert sum(status=='accepted' for _,status in answers)==1
        assert sum('retelling' in status for _,status in answers)==1
        with connect(tmp_path) as db:assert db.execute('SELECT COUNT(*) FROM semantic_plots').fetchone()[0]==1
    finally:
        for process in processes:
            if process.is_alive():process.terminate();process.join(timeout=5)
