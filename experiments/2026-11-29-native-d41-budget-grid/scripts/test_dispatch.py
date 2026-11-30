import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dispatch
import archive_completed
import prepare_storage

IDS=[f'd41-s5-r25-t{t:02d}-rep{r:02d}' for t in (40,35,30,25,20) for r in range(1,9)]
CURRENT=[f'current-{i}' for i in range(12)]
QUEUE={'run_ids':IDS,'wait_for':CURRENT,'max_parallel':12}


def states():return {**{r:'completed' for r in CURRENT},**{r:'pending' for r in IDS}}


class QueueTests(unittest.TestCase):
    def test_no_maintenance_or_launch_without_separate_authorization(self):
        with tempfile.TemporaryDirectory() as d:
            b=Path(d);(b/'manifest.json').write_text(json.dumps({'runs':[{'run_id':r} for r in CURRENT+IDS]}))
            def state(_base,entry):return 'completed' if entry['run_id'] in CURRENT else 'pending'
            with patch.object(dispatch,'run_state',side_effect=state),patch.object(dispatch,'active_count',return_value=0),patch.object(dispatch.subprocess,'run') as command:
                result=dispatch.tick(b,QUEUE)
            self.assertEqual(result['phase'],'waiting_for_storage_authorization');command.assert_not_called()
    def test_waits_for_entire_current_batch(self):
        s=states();s[CURRENT[-1]]='running'
        self.assertEqual(dispatch.select(QUEUE,s,1),('waiting_for_current_batch',[]))
    def test_initial_order_and_twelve_limit(self):
        self.assertEqual(dispatch.select(QUEUE,states(),0)[1],IDS[:12])
        self.assertEqual(IDS[:8],[f'd41-s5-r25-t40-rep{i:02d}' for i in range(1,9)])
        self.assertEqual(IDS[8:12],[f'd41-s5-r25-t35-rep{i:02d}' for i in range(1,5)])
    def test_refill_in_order_without_relaunch(self):
        s=states()
        for r in IDS[:5]:s[r]='completed'
        for r in IDS[5:12]:s[r]='running'
        self.assertEqual(dispatch.select(QUEUE,s,7)[1],IDS[12:17])
    def test_no_slots_no_launch(self):self.assertEqual(dispatch.select(QUEUE,states(),12)[1],[])
    def test_no_unlisted_configuration(self):self.assertEqual(len(IDS),40);self.assertEqual(len(set(IDS)),40)
    def test_failure_is_not_retried_or_hidden(self):
        s=states();s[IDS[0]]='failed'
        self.assertEqual(dispatch.select(QUEUE,s,0),('held_failed_run',[]))
    def test_finishes_exact_batch(self):
        s={r:'completed' for r in CURRENT+IDS}
        self.assertEqual(dispatch.select(QUEUE,s,0),('completed',[]))
    def test_completed_scores_do_not_override_active_service(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(dispatch,'unit_state',return_value={'ActiveState':'active'}):
                self.assertEqual(dispatch.run_state(Path(d),{'run_id':'run','rounds':25}),'running')
    def test_incomplete_run_never_counts_as_completed(self):
        with tempfile.TemporaryDirectory() as d:
            b=Path(d);(b/'operator').mkdir();(b/'operator/run.launched.json').write_text('{}')
            root=b/'runs/run/PvpTournament.test';root.mkdir(parents=True);(root/'metadata.json').write_text(json.dumps({'round_stats':{'0':{},'1':{}}}))
            with patch.object(dispatch,'unit_state',return_value={'ActiveState':'inactive','ExecMainStatus':'0'}):
                self.assertEqual(dispatch.run_state(b,{'run_id':'run','rounds':25}),'failed')
    def test_storage_allows_empty_or_stopped_task_listing(self):
        self.assertEqual(prepare_storage.non_stopped_tasks('TASK PID STATUS\n'), [])
        self.assertEqual(prepare_storage.non_stopped_tasks('TASK PID STATUS\nold-task 123 STOPPED\n'), [])
    def test_storage_blocks_running_paused_or_unknown_tasks(self):
        for status in ('RUNNING', 'PAUSED', 'UNKNOWN', 'CREATED'):
            self.assertEqual(prepare_storage.non_stopped_tasks('TASK PID STATUS\nbusy 123 ' + status), ['busy'])
    def test_storage_rejects_unrecognized_task_listing(self):
        for listing in ('', 'help output', 'TASK PID STATUS\ntruncated-row'):
            with self.assertRaises(RuntimeError):
                prepare_storage.non_stopped_tasks(listing)
    def test_storage_changes_only_root(self):
        text="version = 3\nroot = '/var/lib/containerd'\nstate = '/run/containerd'\n[grpc]\naddress = '/run/containerd/containerd.sock'\n"
        old,new=prepare_storage.change_root(text,Path('/data/marketclash-native/containerd'))
        self.assertEqual(old,'/var/lib/containerd');self.assertIn("state = '/run/containerd'",new)
    def test_archive_stream_exact_copy_and_failure(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d)/'code.tar.gz'
            r=archive_completed.compressed_stream([sys.executable,'-c','import sys;sys.stdout.buffer.write(b"abc"*100000)'],dest)
            self.assertEqual(r['uncompressed_sha256'],hashlib.sha256(b'abc'*100000).hexdigest())
            bad=Path(d)/'failed.tar.gz'
            with self.assertRaises(RuntimeError):archive_completed.compressed_stream([sys.executable,'-c','raise SystemExit(1)'],bad)
            self.assertFalse(bad.exists())
    def test_storage_not_called_while_current_batch_runs(self):
        with tempfile.TemporaryDirectory() as d:
            b=Path(d);(b/'manifest.json').write_text(json.dumps({'runs':[{'run_id':r} for r in CURRENT+IDS]}))
            with patch.object(dispatch,'run_state',return_value='running'),patch.object(dispatch,'active_count',return_value=12),patch.object(dispatch.subprocess,'run') as command:
                result=dispatch.tick(b,QUEUE)
            self.assertEqual(result['phase'],'waiting_for_current_batch');command.assert_not_called()

if __name__=='__main__':unittest.main()
