import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from studio.local_models import _install, model_status


def test_interrupted_install_reuses_verified_files_and_pinned_revision(tmp_path, monkeypatch):
    import huggingface_hub
    payloads={'model.bin':b'real bytes for checksum contract','config.json':b'{}','tokenizer.json':b'{}'}
    siblings=[SimpleNamespace(rfilename=name,size=len(data),lfs={'sha256':hashlib.sha256(data).hexdigest()})
              for name,data in payloads.items()]
    revisions=[]
    class API:
        def model_info(self,repo_id,**kwargs):
            revisions.append(kwargs.get('revision'))
            return SimpleNamespace(sha='immutable-snapshot',siblings=siblings)
    downloaded=[]
    fail=[True]
    def download(*,repo_id,filename,revision,local_dir):
        assert revision=='immutable-snapshot'
        downloaded.append(filename)
        if filename=='config.json' and fail[0]:
            raise OSError('simulated interrupted transfer')
        path=Path(local_dir)/filename
        path.write_bytes(payloads[filename])
        return str(path)
    monkeypatch.setattr(huggingface_hub,'HfApi',API)
    monkeypatch.setattr(huggingface_hub,'hf_hub_download',download)
    _install(tmp_path,'tiny')
    first=model_status(tmp_path,'tiny')
    assert first['state']=='failed' and first['resumable'] and not first['installed']
    assert (tmp_path/'models/asr/.tiny-staging/model.bin').is_file()
    fail[0]=False
    _install(tmp_path,'tiny')
    assert model_status(tmp_path,'tiny')['installed']
    assert downloaded.count('model.bin')==1
    assert revisions==[None,'immutable-snapshot']
    assert not (tmp_path/'models/asr/.tiny-staging').exists()
    manifest=json.loads((tmp_path/'models/asr/tiny/felinema-install.json').read_text())
    assert manifest['revision']=='immutable-snapshot'
