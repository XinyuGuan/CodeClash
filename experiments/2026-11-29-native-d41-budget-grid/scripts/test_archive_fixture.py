"""GNU/Linux end-to-end archive fixture. Fake Docker/systemd; real Git, tar and checksums."""
import gzip,json,os,shutil,subprocess,tarfile,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import archive_completed

class ArchiveFixture(unittest.TestCase):
    def test_full_archive_tags_and_verified_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            t=Path(tmp);base=t/'experiment';root=base/'runs/fixture/PvpTournament.fixture'
            root.mkdir(parents=True);(base/'tmp').mkdir();(base/'operator').mkdir()
            (base/'operator/fixture.launched.json').write_text('{"unit":"fixture.service"}')
            (root/'feedback').mkdir();(root/'feedback/public.json').write_text('{"public":true}')
            (root/'development-tests').mkdir();(root/'development-tests/result.json').write_text('{"test":true}')
            (root/'rounds').mkdir();(root/'rounds/scores.json').write_text('[0,1,2]')
            fakebin=t/'bin';fakebin.mkdir();registry=t/'registry';registry.mkdir()
            docker='''#!/usr/bin/env python3
import json,os,sys,shutil,subprocess
from pathlib import Path
args=sys.argv[1:]; registry=Path(os.environ['FIXTURE_REGISTRY'])
cid=args[1].split(':')[0];path=registry/(cid+'.json');data=json.loads(path.read_text())
if args[0]=='inspect':
 if data.get('removed'):sys.stderr.write('No such container');sys.exit(1)
 print(json.dumps([{'State':{'Running':False}}]))
elif args[0]=='cp':shutil.copytree(Path(data['root'])/'workspace/.git',args[2])
elif args[0]=='export':sys.exit(subprocess.call(['tar','-cf','-','-C',data['root'],'.']))
elif args[0]=='rm':data['removed']=True;path.write_text(json.dumps(data))
else:raise RuntimeError(args)
'''
            (fakebin/'docker').write_text(docker);(fakebin/'docker').chmod(0o755)
            (fakebin/'systemctl').write_text('#!/bin/sh\necho inactive\n');(fakebin/'systemctl').chmod(0o755)
            agents=[];players=[];ids=[]
            env={**os.environ,'PATH':str(fakebin)+':'+os.environ['PATH'],'FIXTURE_REGISTRY':str(registry),'GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_SYSTEM':'/dev/null'}
            for i,name in enumerate(('arena','alpha','beta','gamma','delta'),1):
                cid=f'{i:064x}';ids.append(cid);fs=t/('fs-'+name);workspace=fs/'workspace';workspace.mkdir(parents=True)
                branch='game' if name=='arena' else 'game.'+name
                def git(*args):return subprocess.run(['git','-C',str(workspace),*args],check=True,capture_output=True,env=env)
                git('init','-b',branch);git('config','user.email','fixture@example.invalid');git('config','user.name','Fixture');git('config','commit.gpgsign','false')
                for rnd in range(3):
                    (workspace/'trader.py').write_text(f'round_number = {rnd}\n')
                    git('add','.');git('commit','-m',str(rnd))
                    if name!='arena':git('tag',f'{name}-uuid-round-{rnd}')
                (registry/(cid+'.json')).write_text(json.dumps({'root':str(fs)}))
                if name!='arena':
                    agents.append({'name':name,'branch_name':branch,'player_unique_id':name+'-uuid'})
                    players.append({'name':name,'config':{'agent':{'step_limit':40},'model':{'model_name':'fixture'}}})
                    folder=root/'players'/name;folder.mkdir(parents=True)
                    (folder/'changes_r2.json').write_text('{"large_diff":"preserve me"}')
                    (folder/'changes_r1.json.gz').write_bytes(gzip.compress(b'{"old_diff":"preserve compressed bytes"}'))
                    (folder/(name+'_r2.traj.json')).write_text('{"conversation":"keep directly"}')
            metadata={'config':{'tournament':{'rounds':2},'game':{'market':'fixture'},'players':players},'round_stats':{str(i):{} for i in range(3)},'game':{'game_id':'game'},'agents':agents}
            (root/'metadata.json').write_text(json.dumps(metadata))
            (root/'everything.log').write_text('\n'.join(f'Started container minisweagent-fixture with ID {cid}' for cid in ids))
            unrelated=t/'unrelated.txt';unrelated.write_text('preserve unrelated data')
            with patch.dict(os.environ,env):archive_completed.archive(base,'fixture');archive_completed.archive(base,'fixture')
            receipt=json.loads((base/'archives/fixture/receipt.json').read_text())
            self.assertTrue(receipt['cleanup_complete']);self.assertEqual(receipt['snapshots'],12)
            self.assertTrue(all(json.loads((registry/(cid+'.json')).read_text())['removed'] for cid in ids))
            self.assertFalse((root/'feedback').exists());self.assertFalse((root/'development-tests').exists())
            self.assertFalse((root/'players/alpha/changes_r2.json').exists())
            self.assertFalse((root/'players/alpha/changes_r1.json.gz').exists())
            self.assertTrue((root/'players/alpha/alpha_r2.traj.json').exists());self.assertTrue((root/'rounds/scores.json').exists())
            self.assertEqual(unrelated.read_text(),'preserve unrelated data')
            with tarfile.open(base/'archives/fixture/native-records.tar.gz') as archive:
                self.assertIn(b'preserve me',archive.extractfile(root.name+'/players/alpha/changes_r2.json').read())
                self.assertIn(b'preserve compressed bytes',gzip.decompress(archive.extractfile(root.name+'/players/alpha/changes_r1.json.gz').read()))
            with tarfile.open(base/'snapshots/fixture/alpha/round-02.tar.gz') as archive:
                self.assertEqual(archive.extractfile('trader.py').read(),b'round_number = 2\n')

if __name__=='__main__':unittest.main()
