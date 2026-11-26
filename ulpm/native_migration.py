"""One-time, explicitly approved conversion of v0.6-v0.16 startup policies.

The privileged worker preserves a root-only archive of every old preference,
converts only positively identified hardware, and disables the old ULPM units.
Nothing here runs automatically when the application or Linux starts.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from .native_persistence import NATIVE_WORKER_SOURCE, legacy_present

# Reuse the independent, allowlisted root worker validation/rendering functions;
# substitute a migration entry point without importing user-controlled app code.
_BASE, _DELIM, _TRAIL = NATIVE_WORKER_SOURCE.rpartition('try:\n main()\nexcept Exception as exc:\n respond(False,str(exc))')
if not _DELIM:
    raise RuntimeError('Native ULPM helper did not match its reviewed entry point')

_MIGRATION_CODE = r'''# Explicit one-time legacy migration; no recurring processes.
def migrate():
 if os.geteuid()!=0:raise ValueError('Administrator permission is required')
 if not any(p.exists() for p in LEGACY):respond(True,'No legacy startup settings were found.')
 if BASE.is_symlink() or (BASE.exists() and (not BASE.is_dir() or BASE.stat().st_uid!=0 or BASE.stat().st_mode&0o022)):
  raise ValueError('Unsafe old ULPM folder')
 # Only exact root-owned, ULPM-managed files are eligible for removal.
 originals={}
 for path in [*LEGACY,STATE,PUBLIC,UDEV,AUDIO,ARCHIVE]:
  if path.is_symlink() or path.parent.is_symlink():raise ValueError('Unexpected system configuration symlink')
  if path.exists():
   st=path.stat()
   if not path.is_file() or st.st_uid!=0 or st.st_mode&0o022 or st.st_size>524288:
    raise ValueError('Unsafe existing file: '+path.name)
   raw=path.read_bytes()
   marker=b'ULPM MANAGED' if path in LEGACY else b'ULPM NATIVE'
   if marker not in raw[:128]:raise ValueError('Cannot replace file not owned by ULPM: '+path.name)
   originals[path]=(raw,stat.S_IMODE(st.st_mode))
  else:originals[path]=None
 old=[]
 policy=Path('/etc/ulpm/policies.json')
 if policy.exists():
  doc=json.loads(policy.read_text(encoding='utf-8'))
  if not isinstance(doc,dict) or doc.get('version')!=1 or doc.get('_managed')!='ULPM MANAGED' or not isinstance(doc.get('policies'),list) or len(doc['policies'])>256:
   raise ValueError('Old ULPM preferences could not be validated')
  old=doc['policies']
 def convert(oldrec):
  if not isinstance(oldrec,dict) or set(oldrec)!={'kind','path','value','identity'}:return None
  k,p,v,i=oldrec['kind'],oldrec['path'],oldrec['value'],oldrec['identity']
  if not isinstance(p,str) or len(p)>1024 or not isinstance(v,str) or not isinstance(i,dict):return None
  if k=='runtime' and v in ('on','auto') and p.startswith('/sys/'):
   try:
    node=Path(p).resolve(strict=True)
    if not node.is_relative_to(Path('/sys/devices')) or node.parent.name!='power' or node.name!='control':return None
    dev=node.parent.parent
    if USB.fullmatch(dev.name):
     parent=dev if ':' not in dev.name else dev.parent
     a,b=read(parent/'idVendor').lower(),read(parent/'idProduct').lower()
     serial=read(parent/'serial') if (parent/'serial').is_file() else ''
     if i=={'bus':'usb','vendor':a,'product':b,'serial':serial} and HEX.fullmatch(a) and HEX.fullmatch(b) and (not serial or re.fullmatch(r'[a-zA-Z0-9._+:-]{1,80}',serial)):
      return {'kind':k,'path':str(node),'value':v,'identity':{'bus':'usb','kernel':dev.name,'vendor':a,'product':b,'serial':serial}}
    if BDF.fullmatch(dev.name):
     a,b=read(dev/'vendor').lower(),read(dev/'device').lower()
     if i=={'bus':'pci','vendor':a,'product':b,'serial':''}:
      return {'kind':k,'path':str(node),'value':v,'identity':{'bus':'pci','kernel':dev.name,'vendor':a,'product':b}}
   except (OSError,ValueError):return None
  if k=='audio' and v.isdecimal() and int(v)<=300:
   try:
    path=Path(p).resolve(strict=True)
    if path.name=='power_save' and path.parent.name=='parameters' and path.parent.parent.name=='snd_hda_intel' and path.is_relative_to(Path('/sys/module')):
     candidate={'kind':'audio','path':str(path),'value':v,'identity':{'module':'snd_hda_intel'}}
     validate(candidate) # Refuse conflicting existing audio-fix.conf
     return candidate
   except (OSError,ValueError):return None
  if k=='wifi' and v in ('on','off') and IFACE.fullmatch(p):
   try:
    uuid=cmd(['/usr/bin/nmcli','-g','GENERAL.CON-UUID','device','show',p],5).lower()
    if UUID.fullmatch(uuid) and cmd(['/usr/bin/nmcli','-g','connection.type','connection','show',uuid],5) in ('802-11-wireless','wifi'):
     return {'kind':k,'path':p,'value':v,'identity':{'uuid':uuid}}
   except (OSError,RuntimeError):return None
  if k=='profile' and p=='system' and v in PROFILE:return {'kind':k,'path':p,'value':v,'identity':{}}
  if k=='tuned' and p=='system' and v in TUNED:return {'kind':k,'path':p,'value':v,'identity':{}}
  return None
 converted={};skipped=[]
 for r in old:
  new=convert(r)
  if new:converted[(new['kind'],new['path'])]=new
  else:
   # Preserve all old raw data in root-only archive, not boot-applied.
   skipped.append((str(r.get('kind','unknown')) if isinstance(r,dict) else 'invalid')[:40])
 if old and not converted:
  raise ValueError('None of the older device preferences could be migrated safely. Old startup settings were left intact.')
 previous=[]
 if STATE.exists():
  data=json.loads(STATE.read_text(encoding='utf-8'))
  if data.get('_managed')!='ULPM NATIVE' or data.get('version')!=2 or not isinstance(data.get('policies'),list):raise ValueError('Invalid existing native state')
  previous=data['policies']
 index={(r['kind'],r['path']):r for r in previous}
 index.update(converted)
 allrecs=list(index.values())
 if len(allrecs)>256:raise ValueError('Too many saved preferences')
 # Use root-only archive, even if all preferences convert, for an audit trail.
 archive={'_managed':'ULPM NATIVE','version':2,'legacy_policies':old,'unconverted_count':len(skipped),
          'note':'Archived old ULPM preferences. Not an executable restore policy.'}
 staged={ARCHIVE:json.dumps(archive,sort_keys=True,indent=2)+'\n',
         STATE:json.dumps({'_managed':'ULPM NATIVE','version':2,'policies':allrecs},sort_keys=True,indent=2)+'\n',
         PUBLIC:json.dumps({'_managed':'ULPM NATIVE','version':2,'policies':[{x:r[x] for x in ('kind','path','value')} for r in allrecs]},sort_keys=True,indent=2)+'\n',
         UDEV:render_udev(allrecs),AUDIO:render_audio(allrecs)}
 # Store original active values so we can undo live modifications if needed.
 live=[]
 for r in converted.values():
  if r['kind'] in ('audio','runtime'):
   now=read(Path(r['path']))
   if now not in ('auto','on') and r['kind']=='runtime':raise ValueError('Invalid current device value')
   if now!=r['value']:
    live.append({'kind':r['kind'],'path':r['path'],'value':r['value'],'expected':now})
 active=[]
 # NetworkManager preferences belong to the connections; never overwrite
 # all Wi-Fi profiles. Save and potentially undo just those chosen connections.
 was_enabled={}
 for unit in ('ulpm-restore.service','ulpm-restore-late.timer'):
  p=subprocess.run(['/usr/bin/systemctl','is-enabled','--quiet',unit],capture_output=True)
  was_enabled[unit]=p.returncode==0
 nm_backups=[]
 def undo():
  errs=[]
  if live:
   undo_live=[{'kind':r['kind'],'path':r['path'],'expected':r['value'],'value':r['expected']} for r in live]
   try:
    q=subprocess.run([PYTHON,'-I','-c',LIVE_SOURCE],input=json.dumps(undo_live),capture_output=True,text=True,timeout=150)
    if q.returncode or not json.loads(q.stdout).get('ok'):errs.append('current hardware')
   except Exception:errs.append('current hardware')
  for uuid,prev in reversed(nm_backups):
   try:cmd(['/usr/bin/nmcli','connection','modify',uuid,'802-11-wireless.powersave',prev],10)
   except Exception:errs.append('Wi-Fi')
  for path,prior in originals.items():
   try:
    if path.is_symlink() or path.parent.is_symlink():raise ValueError('Changed symlink')
    if path.exists():
     present=path.stat()
     if present.st_uid!=0 or present.st_mode & 0o022 or not path.is_file():raise ValueError('Untrusted replacement')
    if prior is None:
     if path.exists():path.unlink()
    else:
     blob,mode=prior
     path.parent.mkdir(parents=True,exist_ok=True)
     fd,tmp=tempfile.mkstemp(prefix='.ulpm-rollback-',dir=str(path.parent))
     try:
      with os.fdopen(fd,'wb') as handle:handle.write(blob);handle.flush();os.fsync(handle.fileno())
      os.chmod(tmp,mode);os.replace(tmp,path)
     finally:
      if os.path.lexists(tmp):os.unlink(tmp)
   except Exception:errs.append(path.name)
  try:cmd(['/usr/bin/systemctl','daemon-reload'],12)
  except Exception:errs.append('systemd reload')
  for unit,enabled in was_enabled.items():
   if enabled:
    try:cmd(['/usr/bin/systemctl','enable',unit],12)
    except Exception:errs.append('reenable '+unit)
  return errs
 try:
  for path,content in staged.items():atomic(path,content)
  for r in converted.values():
   if r['kind']=='wifi':
    uuid=r['identity']['uuid']
    oldv=cmd(['/usr/bin/nmcli','-g','802-11-wireless.powersave','connection','show',uuid],8)
    cmd(['/usr/bin/nmcli','connection','modify',uuid,'802-11-wireless.powersave','3' if r['value']=='on' else '2'],10)
    nm_backups.append((uuid,oldv))
  if live:
   p=subprocess.run([PYTHON,'-I','-c',LIVE_SOURCE],input=json.dumps(live),capture_output=True,text=True,timeout=150)
   if p.returncode or not json.loads(p.stdout).get('ok'):raise RuntimeError('Current hardware refused a migrated preference')
  if Path('/usr/bin/udevadm').is_file():cmd(['/usr/bin/udevadm','control','--reload'],10)
  for unit in ('ulpm-restore-late.timer','ulpm-restore.service'):
   cmd(['/usr/bin/systemctl','disable','--now',unit],15)
  for path in LEGACY:
   if path.exists():path.unlink()
  cmd(['/usr/bin/systemctl','daemon-reload'],15)
  respond(True,'Old ULPM boot service removed. '+str(len(converted))+' native preferences migrated; '+str(len(skipped))+' unsupported old preferences safely archived (not applied).')
 except Exception as exc:
  errors=undo()
  if errors:raise RuntimeError(str(exc)+'; incomplete rollback: '+', '.join(errors))
  raise
try:
 migrate()
except Exception as exc:
 respond(False,str(exc))
'''

MIGRATION_WORKER_SOURCE = _BASE + _MIGRATION_CODE


def migrate_old_preferences() -> tuple[bool, str]:
    """Must only be called after user confirms moving away from boot services."""
    if not legacy_present():
        return True, 'No old startup policies are present.'
    python = '/usr/bin/python3'
    if not Path(python).is_file():
        return False, 'System Python is unavailable.'
    if os.geteuid() != 0 and not shutil.which('pkexec'):
        return False, 'Administrator authorization is unavailable.'
    args = (['pkexec'] if os.geteuid() != 0 else []) + [python, '-I', '-c', MIGRATION_WORKER_SOURCE]
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=240)
        if p.returncode:
            return False, ('Authorization cancelled.' if p.returncode in (126, 127)
                           else (p.stderr or 'Migration helper failed')[:500])
        result = json.loads(p.stdout.strip())
        return result.get('ok') is True, str(result.get('message', ''))[:700]
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return False, 'Migration not confirmed: ' + str(exc)[:260]
