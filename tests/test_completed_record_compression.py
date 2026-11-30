import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]
SPEC=importlib.util.spec_from_file_location('compression',ROOT/'experiments/2026-11-29-native-d41-budget-grid/scripts/compress_completed_records.py')
c=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(c)

def test_exact_bytes_survive(tmp_path):
    p=tmp_path/'changes_r1.json';original=(b'{"text":"\\n\\u6d4b\\u8bd5"}\r\n'*50000)+b'\x00\xff'
    p.write_bytes(original);r=c.compress(p)
    assert not p.exists()
    assert gzip.decompress(Path(r['file']).read_bytes())==original
    assert r['uncompressed_sha256']==hashlib.sha256(original).hexdigest()
    assert r['compressed_bytes']<r['original_bytes']

def test_changed_file_keeps_original(tmp_path,monkeypatch):
    p=tmp_path/'changes_r1.json';p.write_bytes(b'original'*100)
    stamp=c.fingerprint(p);calls=iter([stamp,(stamp[0],stamp[1],stamp[2]+1)])
    monkeypatch.setattr(c,'fingerprint',lambda path:next(calls))
    with pytest.raises(RuntimeError):c.compress(p)
    assert p.read_bytes()==b'original'*100
    assert not p.with_suffix('.json.gz').exists()

def test_existing_destination_keeps_both(tmp_path):
    p=tmp_path/'changes_r1.json';p.write_bytes(b'original');g=p.with_suffix('.json.gz');g.write_bytes(b'existing')
    with pytest.raises(RuntimeError):c.compress(p)
    assert p.read_bytes()==b'original' and g.read_bytes()==b'existing'

def test_only_scored_old_pvp_records(tmp_path):
    (tmp_path/'operator').mkdir();root=tmp_path/'runs'/'example'/'PvpTournament.example';player=root/'players'/'alpha';player.mkdir(parents=True)
    (root/'metadata.json').write_text(json.dumps({'name':'PvpTournament','round_stats':{'0':{},'1':{},'2':{}}}))
    for n in (1,2,3):(player/f'changes_r{n}.json').write_bytes(b'{}')
    out=c.compress_run(tmp_path,'example')
    assert len(out)==1 and (player/'changes_r1.json.gz').exists()
    assert (player/'changes_r2.json').exists() and (player/'changes_r3.json').exists()

def test_single_player_and_symlink_are_rejected(tmp_path):
    p=tmp_path/'real';p.write_text('keep');link=tmp_path/'changes_r1.json';link.symlink_to(p)
    with pytest.raises(ValueError):c.compress(link)
    (tmp_path/'operator').mkdir();root=tmp_path/'runs'/'x'/'SinglePlayer';root.mkdir(parents=True)
    (root/'metadata.json').write_text(json.dumps({'name':'SinglePlayer','round_stats':{'0':{},'1':{},'2':{}}}))
    with pytest.raises(ValueError):c.compress_run(tmp_path,'x')
