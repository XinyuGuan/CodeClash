"""Losslessly compress host-only records from scored native PvP rounds.

Does not read or change developer containers, prompts, budgets, code or scores.
The per-run lock is also held by archive_completed.py during final archival.
"""
import argparse
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

CHUNK = 1024 * 1024

def save(path, data):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(path)

def fingerprint(path):
    s = path.stat()
    return s.st_ino, s.st_size, s.st_mtime_ns

def compress(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected a regular completed record')
    original = fingerprint(path)
    destination = path.with_suffix(path.suffix + '.gz')
    pending = destination.with_suffix(destination.suffix + '.partial')
    if destination.exists():
        raise RuntimeError('Compressed destination already exists; retain original')
    expected = hashlib.sha256()
    try:
        with path.open('rb') as source, pending.open('wb') as raw:
            with gzip.GzipFile(filename='', mode='wb', fileobj=raw, compresslevel=1, mtime=0) as output:
                for block in iter(lambda: source.read(CHUNK), b''):
                    expected.update(block); output.write(block)
            raw.flush(); os.fsync(raw.fileno())
        observed = hashlib.sha256()
        with gzip.open(pending, 'rb') as stream:
            for block in iter(lambda: stream.read(CHUNK), b''):
                observed.update(block)
        if expected.digest() != observed.digest() or fingerprint(path) != original:
            raise RuntimeError('Record changed or verification failed; retain original')
        pending.replace(destination)
        # fsync directory entry before discarding the verified redundant representation.
        fd = os.open(str(path.parent), os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
        path.unlink()
        return {'file':str(destination), 'uncompressed_sha256':expected.hexdigest(),
                'original_bytes':original[1], 'compressed_bytes':destination.stat().st_size}
    except BaseException:
        pending.unlink(missing_ok=True)
        raise

def compress_run(base, rid):
    lockfile = base/'operator'/(rid+'.maintenance.lock')
    with lockfile.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipt = base/'archives'/rid/'receipt.json'
        if receipt.exists(): return []
        roots = list((base/'runs'/rid).glob('*/metadata.json'))
        if len(roots) != 1: return []
        meta = json.loads(roots[0].read_text())
        if meta.get('name') != 'PvpTournament':
            raise ValueError('Only native PvP host records may be compressed')
        scores = set(map(int, meta.get('round_stats',{})))
        # Keep the newest scored round and all in-progress records in their original form.
        cutoff = max(scores, default=0)-1
        paths = []
        for p in roots[0].parent.glob('players/*/changes_r*.json'):
            n = int(re.fullmatch(r'changes_r(\d+)\.json',p.name).group(1))
            if n in scores and 0 < n <= cutoff: paths.append(p)
        paths.sort(key=lambda p:p.stat().st_size, reverse=True)
        records=[]
        for p in paths:
            item=compress(p);records.append(item)
            with (base/'operator/compressed-records.jsonl').open('a') as output:
                output.write(json.dumps({'run_id':rid,'verified_at_utc':datetime.now(timezone.utc).isoformat(),**item})+'\n')
            print(json.dumps({'run_id':rid,'file':p.name,'freed_mib':round((item['original_bytes']-item['compressed_bytes'])/2**20,1),'free_gib':round(shutil.disk_usage(base).free/2**30,2)}),flush=True)
        return records

def main():
    p=argparse.ArgumentParser();p.add_argument('--base',type=Path,required=True);p.add_argument('--once',action='store_true');a=p.parse_args()
    with (a.base/'operator/compression.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            q=json.loads((a.base/'queue.json').read_text());errors=[]
            # Start with the largest existing run to release capacity early.
            ids=sorted(q['run_ids'],key=lambda rid:sum(p.stat().st_size for p in (a.base/'runs'/rid).glob('*/*/*/changes_r*.json')),reverse=True)
            for rid in ids:
                try:compress_run(a.base,rid)
                except BlockingIOError:continue
                except Exception as e:errors.append({'run_id':rid,'error':str(e)})
            save(a.base/'operator/compression-status.json',{'observed_at_utc':datetime.now(timezone.utc).isoformat(),'free_gib':round(shutil.disk_usage(a.base).free/2**30,2),'errors':errors})
            if a.once:return
            time.sleep(60)

if __name__=='__main__':main()
