"""Reattach preserved MarketClash containers and call the native PvP loop.

This is an explicit recovery command, not an automatic retry or a new training loop.
It never restores a workspace archive, creates player containers, or replays an edit.
"""
import argparse
import copy
import hashlib
import json
import os
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from minisweagent.environments.docker import DockerEnvironmentConfig

from codeclash.agents.minisweagent import MiniSWEAgent
from codeclash.agents.utils import GameContext
from codeclash.arenas.marketclash.marketclash import MarketClashArena, round_seed
from codeclash.arenas.marketclash.public.service import TestService
from codeclash.arenas.marketclash.public.workspace import DESCRIPTION, execution_config, rules_for
from codeclash.constants import DIR_LOGS, DIR_WORK, GH_ORG
from codeclash.tournaments.pvp import PvpTournament
from codeclash.utils.environment import ClashDockerEnvironment
from codeclash.utils.log import add_root_file_handler, get_logger


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def save(path, data):
    pending = path.with_suffix(path.suffix + '.tmp')
    pending.write_text(json.dumps(data, indent=2) + '\n')
    pending.replace(path)


def resume_point(metadata):
    """Require a full round boundary; partial model interactions are never resumed."""
    scores = set(map(int, metadata.get('round_stats', {})))
    if not scores or scores != set(range(max(scores) + 1)):
        raise ValueError('Scores are not a contiguous prefix')
    scored = max(scores)
    target = metadata['config']['tournament']['rounds']
    if scored >= target:
        raise ValueError('Tournament is already complete')
    ends = set()
    for player in metadata['agents']:
        tags = set(map(int, player['round_tags']))
        if not tags or tags != set(range(max(tags) + 1)):
            raise ValueError('Player tags are not a contiguous prefix')
        end = max(tags)
        if set(map(int, player['agent_stats'])) != set(range(1, end + 1)):
            raise ValueError('Missing per-round agent usage')
        if end and player['agent_stats'].get(str(end), player['agent_stats'].get(end))['exit_status'] not in ('Submitted', 'LimitsExceeded'):
            raise ValueError('The last model interaction did not end normally')
        ends.add(end)
    if len(ends) != 1 or next(iter(ends)) not in (scored, scored + 1):
        raise ValueError('Players do not share a completed edit boundary')
    return scored + 1, next(iter(ends)) == scored + 1


def execution_count(metadata):
    return sum(sum(p['valid_submit'] for p in stats['player_stats'].values()) > 1
               for stats in metadata['round_stats'].values())


def attach_environment(config, cid, logger):
    env = object.__new__(ClashDockerEnvironment)
    env.config = DockerEnvironmentConfig(**config)
    env.container_id = cid
    env.logger = logger
    # An inspection or failed recovery must not trigger DockerEnvironment.__del__ cleanup.
    # The operator stops these exact containers only after successful full completion.
    env.cleanup = lambda: None
    return env


def restore_tournament(metadata, root, bindings, *, start_services=True):
    """Restore host bookkeeping only; every subsequent edit uses native MiniSWEAgent.run."""
    start, ready = resume_point(metadata)
    m = copy.deepcopy(metadata)
    if m['config']['game'].get('information_mode', 'market') != 'market':
        raise ValueError('This recovery adapter supports public MarketClash only')
    if m['config']['game'].get('seed') is None:
        raise ValueError('Recovery needs the original configured tournament seed')
    t = object.__new__(PvpTournament)
    t.config = m['config']
    t.name = m['name']
    t.tournament_id = m['tournament_id']
    t._output_dir = Path(root)
    t._metadata = m
    t._metadata['round_stats'] = {int(k): v for k, v in m['round_stats'].items()}
    t.cleanup_on_end = False
    t.early_stop = None
    t.logger = get_logger(t.name, log_path=Path(root)/'tournament.log', emoji='🏆')
    t._root_file_handler = add_root_file_handler(Path(root)/'everything.log')
    game = object.__new__(MarketClashArena)
    game.config = t.config
    game._metadata = m['game']
    game.url_gh = f'git@github.com:{GH_ORG}/MarketClash.git'
    game.artifacts = []
    game._keep_containers = True
    game.log_env = DIR_LOGS
    game.log_local = Path(root)
    game.logger = get_logger('MarketClash', log_path=Path(root)/'game.log', emoji='🏓')
    game.description = DESCRIPTION
    game._rounds_executed = execution_count(m)
    game._tournament_seed = str(t.config['game']['seed'])
    base = bindings['arena']
    game.environment = attach_environment(base['config'], base['container'], game.logger)
    t.game = game
    t.agents = []
    for meta in m['agents']:
        if meta['config']['agent'] != 'mini' or meta['config'].get('push', False):
            raise ValueError('Unsupported player for this preserved-container recovery')
        a = object.__new__(MiniSWEAgent)
        a.config = meta['config']
        a.name = meta['name']
        a._player_unique_id = meta['player_unique_id']
        a._branch_name = meta['branch_name']
        a.push = False
        a._force_push = a.config.get('force_push', False)
        a._metadata = meta
        for key in ('round_tags', 'agent_stats'):
            a._metadata[key] = {int(k): v for k, v in meta[key].items()}
        a.logger = get_logger(a.name, log_path=Path(root)/'players'/a.name/'player.log', emoji='👤')
        binding = bindings['players'][a.name]
        a.environment = attach_environment(binding['config'], binding['container'], a.logger)
        a.game_context = GameContext(id=game.game_id, log_env=game.log_env, log_local=game.log_local,
            name=game.name, player_id=a.name, prompts=t.config['prompts'], round=start,
            rounds=t.rounds, working_dir=str(DIR_WORK), arena_description=game.description)
        t.agents.append(a)
    if start_services:
        game._public_service = TestService(execution_config(game), rules_for(game), Path(root)/'development-tests', game.environment.config.image)
        for a in t.agents:
            game._public_service.register(Path(bindings['players'][a.name]['exchange']), a.environment, a.name)
    return t, start, ready


def checked_bindings(base, rid, root, metadata):
    start, ready = resume_point(metadata)
    last_edit = start if ready else start - 1
    audit = [r for r in json.loads((base/'analysis/recovery-files-audit.json').read_text())['agents'] if r['run_id'] == rid]
    if {r['player'] for r in audit} != {a['name'] for a in metadata['agents']}:
        raise ValueError('Player identity mismatch')
    original = next(r for r in json.loads((base/'analysis/recovery-state-audit.json').read_text()) if r['run_id'] == rid)
    players = {}
    for meta in metadata['agents']:
        name = meta['name']
        row = next(r for r in audit if r['player'] == name)
        cid = row['container']
        info = json.loads(subprocess.check_output(['docker', 'inspect', cid]))[0]
        if not info['State']['Running']:
            raise ValueError('Original container is not running: ' + name)
        trajectory = root/'players'/name/f'{name}_r{last_edit}.traj.json'
        data = json.loads(trajectory.read_text())
        config = data['info']['config']['environment']
        tag = meta['round_tags'].get(str(last_edit), meta['round_tags'].get(last_edit))
        head = subprocess.check_output(['docker','exec','-w',config['cwd'],cid,'git','rev-parse','HEAD'], text=True).strip()
        tagged = subprocess.check_output(['docker','exec','-w',config['cwd'],cid,'git','rev-parse',tag+'^{commit}'], text=True).strip()
        if head != tagged or (last_edit == row['round'] and head != row['commit']):
            raise ValueError('Last submitted Git commit changed: ' + name)
        actual = subprocess.check_output(['docker','exec',cid,'sha256sum','/workspace/trader.py'],text=True).split()[0]
        if last_edit == row['round'] and actual != row['trader_sha256']:
            raise ValueError('Submitted trader changed after the audit: ' + name)
        history = subprocess.check_output(['docker','exec',cid,'sha256sum',f'/logs/edits/{name}_r{last_edit}.traj.json'],text=True).split()[0]
        if history != digest(trajectory):
            raise ValueError('Last-round conversation mismatch: ' + name)
        if not (root/'players'/name/f'changes_r{last_edit}.json').exists():
            raise ValueError('Missing repaired change record: ' + name)
        mounts = [x['Source'] for x in info['Mounts'] if x['Destination'] == '/market-service']
        if len(mounts) != 1:
            raise ValueError('Missing original test service mount')
        players[name] = {'container':cid, 'config':config, 'exchange':mounts[0]}
    arena_ids = {r['id'] for r in original['containers']} - {p['container'] for p in players.values()}
    if len(arena_ids) != 1:
        raise ValueError('Ambiguous original arena container')
    cid = arena_ids.pop()
    info = json.loads(subprocess.check_output(['docker','inspect',cid]))[0]
    if not info['State']['Running']:
        raise ValueError('Original arena container is not running')
    env = copy.deepcopy(next(iter(players.values()))['config'])
    env['run_args'] = []
    if info['Config']['Image'] != env['image']:
        raise ValueError('Original container image mismatch')
    bindings = {'arena':{'container':cid,'config':env}, 'players':players}
    pending_output = root/'market-executions'/f'round-{execution_count(metadata)+1}'
    if pending_output.exists() and any(pending_output.iterdir()):
        raise ValueError('An unfinished market execution needs separate inspection')
    # Check the restored round counter against the last actual engine execution.
    played = [int(k) for k,v in metadata['round_stats'].items() if sum(p['valid_submit'] for p in v['player_stats'].values()) > 1]
    if played:
        n = max(played)
        path = root/'rounds'/str(n)/'execution.json'
        if path.exists(): job = json.loads(path.read_text())
        else:
            with tarfile.open(root/'rounds'/f'round_{n}.tar.gz') as tar:
                job = json.load(tar.extractfile(f'{n}/execution.json'))
        if job['seed'] != round_seed(str(metadata['config']['game']['seed']), execution_count(metadata)-1):
            raise ValueError('Market seed sequence mismatch')
    return bindings


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,required=True)
    parser.add_argument('--run-id',required=True)
    parser.add_argument('--score-only',action='store_true')
    parser.add_argument('--check-only',action='store_true')
    args=parser.parse_args();base=args.base;rid=args.run_id
    root=next((base/'runs'/rid).glob('*/metadata.json')).parent
    path=root/'metadata.json';metadata=json.loads(path.read_text())
    start,ready=resume_point(metadata)
    bindings=checked_bindings(base,rid,root,metadata)
    if args.check_only:
        print(json.dumps({'run_id':rid,'next_round':start,'first_edit_done':ready,'original_containers_verified':True}));return
    backup=root/'metadata.before-recovery.json'
    if not backup.exists():backup.write_bytes(path.read_bytes())
    report_path=base/'operator'/(rid+'.recovery.json')
    report={'run_id':rid,'started_at_utc':datetime.now(timezone.utc).isoformat(),'start_round':start,'first_edit_done':ready,
            'score_only':args.score_only,'source_commit':os.getenv('MARKETCLASH_RECOVERY_COMMIT','uncommitted'),
            'original_metadata_sha256':digest(backup),'config_sha256':hashlib.sha256(json.dumps(metadata['config'],sort_keys=True).encode()).hexdigest(),'containers':{n:b['container'] for n,b in bindings['players'].items()}}
    save(report_path,report)
    t,_,_=restore_tournament(metadata,root,bindings,start_services=not args.score_only)
    try:
        if args.score_only:
            if not ready:raise ValueError('No completed edit awaiting a score')
            t.run_competition_phase(start)
            t.cleanup_handlers()
        else:
            t.run(start_round=start,first_edit_done=ready)
        if t.config != metadata['config']:raise RuntimeError('Configuration changed during recovery')
        report['status']='scored' if args.score_only else 'completed'
        report['finished_at_utc']=datetime.now(timezone.utc).isoformat()
        save(report_path,report)
        if not args.score_only:
            for item in [bindings['arena'],*bindings['players'].values()]:
                subprocess.run(['docker','stop','--time','1',item['container']],check=True,stdout=subprocess.DEVNULL)
    except BaseException as exc:
        report['status']='failed';report['error']=str(exc)[:1000];save(report_path,report)
        raise
    finally:
        if hasattr(t.game,'_public_service'):t.game._public_service.close()


if __name__=='__main__':main()
