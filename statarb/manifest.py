"""Record and verify a local research snapshot without modifying its inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from .bootstrap import file_hash


def _git(repo, *args):
    result=subprocess.run(['git','-C',str(repo),*args],capture_output=True)
    if result.returncode:
        raise ValueError('git command failed: '+result.stderr.decode('utf-8',errors='replace').strip())
    return result.stdout


def _root(path):
    return Path(os.fsdecode(_git(path,'rev-parse','--show-toplevel').strip())).resolve()


def _signature(path):
    """Hash file content or the link itself without following code symlinks."""
    try:
        info=path.lstat()
    except FileNotFoundError:
        return {'type':'missing'}
    mode=stat.S_IMODE(info.st_mode)
    if stat.S_ISLNK(info.st_mode):
        target=os.fsencode(os.readlink(path))
        return {'type':'symlink','sha256':hashlib.sha256(target).hexdigest()}
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'unsupported non-file project entry: {path}')
    return {'type':'file','sha256':file_hash(path),'executable':bool(mode & 0o111)}


def snapshot(repo, excluded=()):
    """Hash tracked and non-ignored untracked files, including dirty contents."""
    root=_root(repo)
    raw=_git(root,'ls-files','--cached','--others','--exclude-standard','-z')
    names=sorted({os.fsdecode(name) for name in raw.split(b'\0') if name})
    excluded=set(excluded)
    files={name:_signature(root/name) for name in names if name not in excluded}
    head=_git(root,'rev-parse','--verify','HEAD').decode('ascii').strip()
    return root,head,files


def create(repo, files, output, note=''):
    """Create a snapshot object. `files` maps labels to regular file paths."""
    root=_root(repo); destination=Path(output).resolve()
    if destination.exists(): raise ValueError('manifest output already exists')
    try: excluded=[destination.relative_to(root).as_posix()]
    except ValueError: excluded=[]
    tracked={os.fsdecode(name) for name in _git(root,'ls-files','--cached','-z').split(b'\0') if name}
    if excluded and excluded[0] in tracked:
        raise ValueError('manifest output must not replace a tracked project path')
    if not isinstance(files,dict) or not files:
        raise ValueError('at least one labelled file is required')
    recorded={}
    for label,raw in files.items():
        if not isinstance(label,str) or not label.strip() or label!=label.strip():
            raise ValueError('file labels must be nonempty without surrounding whitespace')
        path=Path(os.path.abspath(raw))
        if path.resolve()==destination: raise ValueError('manifest output must differ from files')
        if not path.is_file(): raise ValueError(f'labelled file does not exist: {label}')
        recorded[label]={'path':str(path),'resolved_path':str(path.resolve()),'sha256':file_hash(path)}
    root,head,code=snapshot(root,excluded)
    return {'schema':1,'created_utc':datetime.now(timezone.utc).isoformat(),
            'repo':str(root),'git_head':head,'python_version':platform.python_version(),
            'platform':platform.platform(),'note':note,'excluded_manifest_paths':excluded,
            'project_files':code,'files':recorded}


def verify(manifest, repo=None):
    """Compare current files, Git commit and interpreter to a saved snapshot."""
    if not isinstance(manifest,dict) or manifest.get('schema')!=1:
        raise ValueError('unsupported manifest schema')
    if not isinstance(manifest.get('project_files'),dict) or not isinstance(manifest.get('files'),dict):
        raise ValueError('invalid manifest files')
    excluded=manifest.get('excluded_manifest_paths',[])
    if not isinstance(excluded,list) or any(not isinstance(p,str) for p in excluded):
        raise ValueError('invalid manifest exclusions')
    root,head,current=snapshot(repo or manifest['repo'],excluded)
    original=manifest['project_files']
    added=sorted(set(current)-set(original)); removed=sorted(set(original)-set(current))
    changed=sorted(p for p in set(current)&set(original) if current[p]!=original[p])
    file_results={}
    for label,info in manifest['files'].items():
        if not isinstance(info,dict) or not isinstance(info.get('path'),str) or not isinstance(info.get('sha256'),str):
            raise ValueError('invalid labelled file record')
        path=Path(info['path'])
        digest=file_hash(path) if path.is_file() else None
        same_target=str(path.resolve())==info.get('resolved_path')
        file_results[label]={'path':str(path),'status':'missing' if digest is None else 'ok' if digest==info['sha256'] and same_target else 'changed'}
    git_match=head==manifest.get('git_head')
    python_match=platform.python_version()==manifest.get('python_version')
    ok=git_match and python_match and not (added or removed or changed) and all(v['status']=='ok' for v in file_results.values())
    return {'ok':ok,'repo':str(root),'git_head_match':git_match,'python_version_match':python_match,
            'added_project_files':added,'removed_project_files':removed,'changed_project_files':changed,'files':file_results}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    make=sub.add_parser('create',help='record current project and explicitly labelled files')
    make.add_argument('--repo',default='.')
    make.add_argument('--file',action='append',nargs=2,metavar=('LABEL','PATH'),required=True)
    make.add_argument('--note',default=''); make.add_argument('--output',required=True)
    check=sub.add_parser('verify',help='compare a saved manifest against current state')
    check.add_argument('--manifest',required=True); check.add_argument('--repo')
    args=parser.parse_args()
    try:
        if args.action=='create':
            labels=[item[0] for item in args.file]
            if len(labels)!=len(set(labels)): raise ValueError('file labels must be unique')
            result=create(args.repo,dict(args.file),args.output,args.note)
            destination=Path(args.output).resolve()
            # Exclusive creation prevents accidental replacement of an existing file.
            with open(destination,'x',encoding='utf-8') as f:
                json.dump(result,f,indent=2,allow_nan=False); f.write('\n')
            print(json.dumps({'output':str(destination),'git_head':result['git_head'],
                              'project_file_count':len(result['project_files']),'labelled_files':list(result['files'])},indent=2))
        else:
            with open(args.manifest,encoding='utf-8') as f: manifest=json.load(f)
            result=verify(manifest,args.repo)
            print(json.dumps(result,indent=2,allow_nan=False))
            if not result['ok']: return 1
    except (OSError,ValueError,KeyError,TypeError) as exc:
        parser.error(str(exc))
    return 0


if __name__=='__main__': sys.exit(main())
