"""ULPM native persistent backends. No boot agent, no autostart service.

Every supported option maps to a setting handled by Linux itself: udev,
modprobe, NetworkManager, the active power-profile service or desktop settings.
This module imports safely without writing to the host. Only a user-confirmed
transaction starts an isolated, single-use PolicyKit worker.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from .controls import Control, _verified_sysfs, current_value
from .power_profiles import PPD_MODES, TUNED_SAFE
from . import wifi_profiles

STATE = Path('/etc/ulpm/native-state.json')
PUBLIC_STATUS = Path('/etc/ulpm/native-status.json')
LEGACY_POLICY = Path('/etc/ulpm/policies.json')
_ID = re.compile(r'[0-9a-f]{4}')
_IFACE = re.compile(r'[a-zA-Z0-9_.:-]{1,32}')
_BDF = re.compile(r'0000:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]')
_USB_NODE = re.compile(r'[0-9]+-[0-9]+(?:\.[0-9]+)*(:[0-9]+\.[0-9]+)?')


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return ''


def _hardware_record(path: str, value: str) -> dict | None:
    """Only target the actual USB/PCI device event, not transient HID inputs."""
    candidate = Path(path)
    if not candidate.is_absolute():
        return None
    try:
        real = candidate.resolve(strict=True)
        if not real.is_relative_to(Path('/sys/devices')) or real.name != 'control' or real.parent.name != 'power':
            return None
        node = real.parent.parent
        kernel = node.name
        if _USB_NODE.fullmatch(kernel):
            parent = node if ':' not in kernel else node.parent
            vendor, product = _text(parent / 'idVendor').lower(), _text(parent / 'idProduct').lower()
            if not _ID.fullmatch(vendor) or not _ID.fullmatch(product):
                return None
            serial = _text(parent / 'serial')
            # A serial, when available, adds an extra identity check. A port
            # name is always used to prevent affecting another same-model USB device.
            if serial and not re.fullmatch(r'[a-zA-Z0-9._+:-]{1,80}', serial):
                return None
            return {'kind':'runtime','path':str(real),'value':value,
                    'identity':{'bus':'usb','kernel':kernel,'vendor':vendor,'product':product,'serial':serial}}
        if _BDF.fullmatch(kernel):
            vendor, product = _text(node/'vendor').lower(), _text(node/'device').lower()
            if not re.fullmatch(r'0x[0-9a-f]{4}', vendor) or not re.fullmatch(r'0x[0-9a-f]{4}', product):
                return None
            return {'kind':'runtime','path':str(real),'value':value,
                    'identity':{'bus':'pci','kernel':kernel,'vendor':vendor,'product':product}}
    except (OSError, RuntimeError):
        return None
    return None


def _active_wifi_uuid(iface: str) -> str | None:
    """Require an active, saved Wi-Fi profile, not merely a Wi-Fi interface."""
    if not _IFACE.fullmatch(iface) or not shutil.which('nmcli'):
        return None
    try:
        proc = subprocess.run(['nmcli','-g','GENERAL.CON-UUID','device','show',iface],
                              capture_output=True,text=True,timeout=4)
        uuid = proc.stdout.strip()
        if proc.returncode or not re.fullmatch(r'[a-fA-F0-9-]{36}',uuid):
            return None
        p = subprocess.run(['nmcli','-g','connection.type','connection','show',uuid],
                           capture_output=True,text=True,timeout=4)
        if p.returncode or p.stdout.strip() not in ('802-11-wireless','wifi'):
            return None
        return uuid.lower()
    except (OSError, subprocess.TimeoutExpired):
        return None


def _other_audio_options(module: str) -> dict[str,str]:
    """Detect unmanaged audio-driver options; never overwrite existing fixes."""
    result = {}
    for folder in ('/etc/modprobe.d','/run/modprobe.d','/usr/lib/modprobe.d','/lib/modprobe.d'):
        for path in Path(folder).glob('*.conf'):
            if path.name == '90-ulpm-audio.conf':
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except (OSError, UnicodeError):
                continue
            for line in text.splitlines():
                line = line.partition('#')[0].strip()
                match = re.match(r'^options\s+' + re.escape(module) + r'\s+(.+)$',line)
                if match:
                    for part in match.group(1).split():
                        if '=' in part:
                            k,v = part.split('=',1)
                            if k in ('power_save','power_save_controller'):
                                result[k] = v
    return result


def record_for(control: Control, *, target_value: str | None = None) -> dict | None:
    """Read-only preflight for *native* persistence, with no boot service dependency."""
    live = current_value(control)
    if live is None or live != control.current:
        return None
    val = live if target_value is None else target_value
    if control.kind == 'session':
        return {'kind':'session','path':control.path,'value':val,'identity':{}}
    if control.kind == 'profile' and control.path=='system' and val in PPD_MODES and val in control.options:
        return {'kind':'profile','path':'system','value':val,'identity':{}}
    if control.kind == 'tuned' and control.path=='system' and val in TUNED_SAFE and val in control.options:
        return {'kind':'tuned','path':'system','value':val,'identity':{}}
    if control.kind == 'runtime' and val in ('on','auto') and _verified_sysfs(control.path,'runtime'):
        return _hardware_record(control.path,val)
    if control.kind == 'audio' and val.isdigit() and 0 <= int(val) <= 300:
        path = _verified_sysfs(control.path,'audio')
        if not path:
            return None
        module = Path(path).parent.parent.name
        if module != 'snd_hda_intel':
            return None
        external = _other_audio_options(module)
        # If a user already has an audio-fix.conf, the app may read it and
        # detect Off, but must not silently override that person's file.
        # We only enable a switch if its alternate setting does not conflict.
        if external:
            return None
        return {'kind':'audio','path':path,'value':val,'identity':{'module':module}}
    if control.kind == 'wifi_global' and control.path=='system' and val in ('on','off','default'):
        if wifi_profiles.global_state() is not None and wifi_profiles.query_nmcli('-t','-f','RUNNING','general') == 'running':
            return {'kind':'wifi_global','path':'system','value':val,'identity':{}}
    if control.kind == 'wifi_profile' and val in wifi_profiles.POWER_NUMBERS and wifi_profiles.UUID_RE.fullmatch(control.path):
        typ = wifi_profiles.query_nmcli('-g','connection.type','connection','show',control.path)
        if typ in ('802-11-wireless','wifi'):
            return {'kind':'wifi_profile','path':control.path.lower(),'value':val,'identity':{}}
    if control.kind == 'wifi' and val in ('on','off') and _IFACE.fullmatch(control.path):
        uuid = _active_wifi_uuid(control.path)
        if uuid:
            return {'kind':'wifi','path':control.path,'value':val,'identity':{'uuid':uuid}}
    if control.kind == 'sata' and val in ('medium_power','max_performance'):
        path = _verified_sysfs(control.path,'sata')
        if path:
            node = Path(path).parent
            # Host enumeration numbers can change after a reboot. A match
            # against hostN alone risks changing another disk, so don't offer
            # this control until a stable per-port policy backend is verified.
            return None
    return None


def legacy_present() -> bool:
    """Only inspect filesystem: older versions installed systemd boot services."""
    return any(p.exists() for p in (LEGACY_POLICY,
        Path('/etc/ulpm/restore.py'),
        Path('/etc/systemd/system/ulpm-restore.service'),
        Path('/etc/systemd/system/ulpm-restore-late.timer'),
        Path('/etc/udev/rules.d/98-ulpm-power.rules'),
        Path('/etc/NetworkManager/dispatcher.d/98-ulpm-power')))


def read_saved() -> list[dict]:
    """Read an unprivileged, identity-free status index, never the root private data."""
    try:
        data = json.loads(PUBLIC_STATUS.read_text(encoding='utf-8'))
        if (isinstance(data, dict) and data.get('_managed') == 'ULPM NATIVE' and
                data.get('version') == 2 and isinstance(data.get('policies'), list)):
            return [r for r in data['policies'][:256] if isinstance(r,dict) and
                set(r)=={'kind','path','value'}]
    except (OSError, ValueError, TypeError):
        pass
    return []


# Standalone isolated root worker; contains no imports from the user-owned
# application directory and cannot evaluate caller-provided commands.
NATIVE_WORKER_SOURCE = r'''# ULPM NATIVE CONFIGURATION WORKER v4
import json, os, pathlib, re, stat, subprocess, sys, tempfile
from pathlib import Path
BASE=Path('/etc/ulpm')
STATE=BASE/'native-state.json'
PUBLIC=BASE/'native-status.json'
ARCHIVE=BASE/'legacy-policies-archive.json'
UDEV=Path('/etc/udev/rules.d/99-ulpm-native-power.rules')
AUDIO=Path('/etc/modprobe.d/90-ulpm-audio.conf')
WIFI_DEFAULT=Path('/etc/NetworkManager/conf.d/99-ulpm-native-wifi.conf')
MARKER='ULPM NATIVE'
LEGACY=[Path('/etc/ulpm/policies.json'),Path('/etc/ulpm/restore.py'),Path('/etc/systemd/system/ulpm-restore.service'),Path('/etc/systemd/system/ulpm-restore-late.timer'),Path('/etc/udev/rules.d/98-ulpm-power.rules'),Path('/etc/NetworkManager/dispatcher.d/98-ulpm-power')]
HEX=re.compile(r'[0-9a-f]{4}')
BDF=re.compile(r'0000:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]')
USB=re.compile(r'[0-9]+-[0-9]+(?:\.[0-9]+)*(:[0-9]+\.[0-9]+)?')
IFACE=re.compile(r'[a-zA-Z0-9_.:-]{1,32}')
UUID=re.compile(r'[a-f0-9-]{36}')
PROFILE={'power-saver','balanced','performance'}
TUNED={'powersave-bazzite','powersave','powersave-battery-bazzite','balanced-bazzite','balanced','balanced-battery-bazzite','throughput-performance-bazzite','throughput-performance'}
PYTHON='/usr/bin/python3'
LIVE_SOURCE=__LIVE_SOURCE__

def respond(ok,msg):
 print(json.dumps({'ok':bool(ok),'message':str(msg)[:900]}));sys.exit(0)

def cmd(argv,secs=12):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=secs)
 if p.returncode:raise RuntimeError('System service rejected the change: '+(p.stderr or p.stdout)[:180])
 return p.stdout.strip()

def read(path):
 return path.read_text(encoding='ascii').strip()

def check(path):
 if path.is_symlink() or path.parent.is_symlink():raise ValueError('Unsafe configuration path')
 if path.exists():
  s=path.stat()
  if not path.is_file() or s.st_uid!=0 or s.st_mode & 0o022 or s.st_size>524288:raise ValueError('Unsafe existing system file')
  if MARKER not in path.read_text(encoding='utf-8')[:128]:raise ValueError('Refusing to overwrite another program\'s configuration')

def atomic(path,content):
 check(path)
 if path.parent.is_symlink():raise ValueError('Unsafe configuration folder')
 existed=path.parent.exists()
 path.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
 if not existed and path.parent==BASE:os.chmod(BASE,0o755)
 fd,tmp=tempfile.mkstemp(prefix='.ulpm-',dir=str(path.parent))
 try:
  with os.fdopen(fd,'w',encoding='utf-8') as f:
   f.write(content);f.flush();os.fsync(f.fileno())
  os.chmod(tmp,0o600 if path in (STATE,ARCHIVE) else 0o644)
  os.replace(tmp,path)
 finally:
  if os.path.lexists(tmp):os.unlink(tmp)

def global_wifi_state():
 if WIFI_DEFAULT.is_symlink():raise ValueError('Unsafe Wi-Fi configuration path')
 if not WIFI_DEFAULT.exists():return 'default'
 check(WIFI_DEFAULT)
 data=WIFI_DEFAULT.read_text(encoding='utf-8')
 m=re.search(r'^\s*wifi\.powersave\s*=\s*([23])\s*$',data,re.M)
 if m:return 'off' if m.group(1)=='2' else 'on'
 if 'wifi.powersave' in data:raise ValueError('Invalid ULPM Wi-Fi preference')
 return 'default'

def render_wifi_default(recs):
 lines=['# ULPM NATIVE Wi-Fi default preference; maintained by Universal Linux Power Manager']
 choices=[r['value'] for r in recs if r['kind']=='wifi_global']
 if len(choices)>1:raise ValueError('Duplicate Wi-Fi default')
 if choices and choices[0]!='default':
  lines.extend(['[connection]','wifi.powersave='+('3' if choices[0]=='on' else '2')])
 return '\n'.join(lines)+'\n'

def validate(rec):
 if not isinstance(rec,dict) or set(rec)!={'kind','path','value','identity'}:raise ValueError('Invalid persistent setting')
 k,p,v,i=rec['kind'],rec['path'],rec['value'],rec['identity']
 if not isinstance(k,str) or not isinstance(p,str) or not isinstance(v,str) or not isinstance(i,dict) or len(p)>1024:raise ValueError('Invalid setting data')
 if k=='runtime':
  if v not in ('auto','on') or not p.startswith('/sys/'):raise ValueError('Invalid runtime power setting')
  path=Path(p).resolve(strict=True)
  if not path.is_relative_to(Path('/sys/devices')) or path.name!='control' or path.parent.name!='power':raise ValueError('Invalid power path')
  node=path.parent.parent
  if i.get('bus')=='usb' and set(i)=={'bus','kernel','vendor','product','serial'}:
   if node.name!=i['kernel'] or not USB.fullmatch(node.name):raise ValueError('USB port changed')
   parent=node if ':' not in node.name else node.parent
   if read(parent/'idVendor').lower()!=i['vendor'] or read(parent/'idProduct').lower()!=i['product'] or not HEX.fullmatch(i['vendor']) or not HEX.fullmatch(i['product']):raise ValueError('USB identity changed')
   serial=(read(parent/'serial') if (parent/'serial').is_file() else '')
   if serial!=i['serial'] or (serial and not re.fullmatch(r'[a-zA-Z0-9._+:-]{1,80}',serial)):raise ValueError('USB serial changed')
   return ('udev',p,v,i)
  if i.get('bus')=='pci' and set(i)=={'bus','kernel','vendor','product'}:
   if node.name!=i['kernel'] or not BDF.fullmatch(node.name) or not re.fullmatch(r'0x[0-9a-f]{4}',i['vendor']) or not re.fullmatch(r'0x[0-9a-f]{4}',i['product']) or read(node/'vendor').lower()!=i['vendor'] or read(node/'device').lower()!=i['product']:raise ValueError('PCI identity changed')
   return ('udev',p,v,i)
  raise ValueError('Unsupported device type for persistent udev rule')
 if k=='audio':
  path=Path(p).resolve(strict=True)
  if not path.is_relative_to(Path('/sys/module')) or path.name!='power_save' or path.parent.name!='parameters' or path.parent.parent.name != 'snd_hda_intel' or i!={'module':path.parent.parent.name}:raise ValueError('Invalid audio driver')
  if not v.isdigit() or int(v)>300:raise ValueError('Invalid audio delay')
  for folder in ('/etc/modprobe.d','/run/modprobe.d','/usr/lib/modprobe.d','/lib/modprobe.d'):
   for conf in Path(folder).glob('*.conf'):
    if conf == AUDIO:continue
    try: lines=conf.read_text(encoding='utf-8').splitlines()
    except (OSError,UnicodeError):continue
    for line in lines:
     m=re.match(r'^\s*options\s+'+re.escape(i['module'])+r'\s+(.+)',line.partition('#')[0])
     if m and re.search(r'(?<![a-z_])power_save(?:_controller)?\s*=',m.group(1)):
      raise ValueError('An existing audio driver fix is active. ULPM will not overwrite or contradict it.')
  return ('audio',p,v,i)
 if k=='wifi_global':
  if p!='system' or v not in ('on','off','default') or i!={}:raise ValueError('Invalid global Wi-Fi setting')
  return ('wifi_global',p,v,i)
 if k=='wifi_profile':
  if not UUID.fullmatch(p) or v not in ('on','off','default','ignore') or i!={}:raise ValueError('Invalid saved Wi-Fi profile settings')
  typ=cmd(['/usr/bin/nmcli','-g','connection.type','connection','show',p],5)
  if typ not in ('802-11-wireless','wifi'):raise ValueError('Not an existing saved Wi-Fi connection')
  return ('wifi_profile',p,v,i)
 if k=='wifi':
  if not IFACE.fullmatch(p) or v not in ('on','off') or set(i)!={'uuid'} or not UUID.fullmatch(i['uuid']):raise ValueError('Invalid Wi-Fi settings')
  uuid=cmd(['/usr/bin/nmcli','-g','GENERAL.CON-UUID','device','show',p],5)
  if uuid.lower()!=i['uuid']:raise ValueError('Wi-Fi connection changed. Refresh first')
  typ=cmd(['/usr/bin/nmcli','-g','connection.type','connection','show',uuid],5)
  if typ not in ('802-11-wireless','wifi'):raise ValueError('Not a Wi-Fi profile')
  return ('wifi',p,v,i)
 if k=='profile' and p=='system' and v in PROFILE and i=={}:return ('profile',p,v,i)
 if k=='tuned' and p=='system' and v in TUNED and i=={}:return ('tuned',p,v,i)
 raise ValueError('No supported native persistent configuration for this setting')

def render_udev(recs):
 lines=['# ULPM NATIVE device power preferences; maintained by Universal Linux Power Manager']
 for rec in sorted(recs,key=lambda r:(r['path'],r['value'])):
  if rec['kind']!='runtime':continue
  i=rec['identity'];k=i['kernel'];v=rec['value']
  if i['bus']=='usb':
   kind='usb_interface' if ':' in k else 'usb_device'
   fields=['ACTION=="add"','SUBSYSTEM=="usb"',f'ENV{{DEVTYPE}}=="{kind}"',f'KERNEL=="{k}"']
   if ':' in k:
    fields.extend([f'ATTRS{{idVendor}}=="{i["vendor"]}"',f'ATTRS{{idProduct}}=="{i["product"]}"'])
    if i['serial']:fields.append(f'ATTRS{{serial}}=="{i["serial"]}"')
   else:
    fields.extend([f'ATTR{{idVendor}}=="{i["vendor"]}"',f'ATTR{{idProduct}}=="{i["product"]}"'])
    if i['serial']:fields.append(f'ATTR{{serial}}=="{i["serial"]}"')
  else:
   fields=['ACTION=="add"','SUBSYSTEM=="pci"',f'KERNEL=="{k}"',f'ATTR{{vendor}}=="{i["vendor"]}"',f'ATTR{{device}}=="{i["product"]}"']
  fields.append(f'ATTR{{power/control}}="{v}"')
  lines.append(', '.join(fields))
 return '\n'.join(lines)+'\n'

def render_audio(recs):
 lines=['# ULPM NATIVE module power-saving preferences; maintained by Universal Linux Power Manager']
 for rec in sorted(recs,key=lambda r:r['identity']['module']):
  if rec['kind']!='audio':continue
  module=rec['identity']['module'];val=rec['value']
  opts=f'options {module} power_save={val}'
  if module=='snd_hda_intel':opts+=' power_save_controller='+('N' if val=='0' else 'Y')
  lines.append(opts)
 return '\n'.join(lines)+'\n'

def legacy_check():
 # Never remove old boot settings silently. If they are installed, require an
 # explicit migration phase that can preserve every recorded preference.
 legacy=[p for p in LEGACY if p.exists()]
 if legacy:
  raise ValueError('Legacy ULPM reboot service/configuration detected. Migrate it before using native mode; no changes were made.')

def main():
 if os.geteuid()!=0:raise ValueError('Administrator permission is required')
 if BASE.is_symlink() or (BASE.exists() and (not BASE.is_dir() or BASE.stat().st_uid!=0 or BASE.stat().st_mode&0o022)):
  raise ValueError('Unsafe ULPM configuration folder')
 payload=json.loads(sys.stdin.read(131073))
 if not isinstance(payload,dict) or set(payload)!={'changes','records'}:raise ValueError('Invalid request')
 changes,recs=payload['changes'],payload['records']
 if not isinstance(changes,list) or not isinstance(recs,list) or not 1<=len(changes)==len(recs)<=128:raise ValueError('Invalid number of settings')
 legacy_check()
 plans={}
 for a,b in zip(changes,recs):
  if not isinstance(a,dict) or set(a)!={'kind','path','value','expected'} or (a['kind'],a['path'],a['value'])!=(b.get('kind'),b.get('path'),b.get('value')):raise ValueError('Changes do not match approval')
  plans[(a['kind'],a['path'])]=a
  validate(b)
  if a['kind']=='wifi_global' and global_wifi_state()!=a['expected']:
   raise ValueError('The Wi-Fi default setting changed. Refresh first.')
  if a['kind']=='wifi_profile':
   current=cmd(['/usr/bin/nmcli','-g','802-11-wireless.powersave','connection','show',a['path']],5)
   m=re.fullmatch(r'([0-3])(?:\s+\([^\r\n]{1,60}\))?',current)
   states={'0':'default','1':'ignore','2':'off','3':'on'}
   if not m or states[m.group(1)]!=a['expected']:
    raise ValueError('The saved Wi-Fi setting changed. Refresh first.')
  if a['kind'] in ('runtime','audio') and read(Path(a['path']))!=a['expected']:
   raise ValueError('The hardware setting changed before the operation. Refresh first.')
 if len(plans)!=len(changes):raise ValueError('Duplicate changes')
 # All backend config is generated from the fully checked saved choices.
 check(STATE);check(PUBLIC);check(UDEV);check(AUDIO);check(WIFI_DEFAULT)
 previous=[]
 if STATE.exists():
  old=json.loads(STATE.read_text(encoding='utf-8'))
  if old.get('_managed')!='ULPM NATIVE' or old.get('version')!=2 or not isinstance(old.get('policies'),list):raise ValueError('Invalid previous native preferences')
  previous=old['policies']
 index={(r['kind'],r['path']):r for r in previous}
 # Consolidate older interface-based Wi-Fi policy records into the saved
 # connection's UUID, rather than keeping conflicting duplicate preferences.
 for rec in recs:
  if rec['kind']=='wifi_profile':
   for key,old in list(index.items()):
    if old.get('kind')=='wifi' and old.get('identity',{}).get('uuid')==rec['path']:
     del index[key]
  index[(rec['kind'],rec['path'])]=rec
 allrecs=list(index.values())
 if len(allrecs)>256:raise ValueError('Too many managed settings')
 # Check existing saved settings before blindly writing another rule.
 for rec in allrecs:
  if rec in recs:continue
  if rec['kind'] not in ('audio','runtime','wifi','wifi_profile','wifi_global','profile','tuned'):raise ValueError('Unsupported existing configuration')
  if rec['kind']=='runtime':
   i=rec['identity']; k=i.get('kernel',''); v=rec['value']
   if v not in ('on','auto') or i.get('bus') not in ('usb','pci') or not (USB.fullmatch(k) if i['bus']=='usb' else BDF.fullmatch(k)):
    raise ValueError('Unsafe previously stored device match')
   if not (HEX.fullmatch(i.get('vendor','')) if i['bus']=='usb' else re.fullmatch(r'0x[0-9a-f]{4}',i.get('vendor',''))):raise ValueError('Unsafe device vendor identifier')
   if not (HEX.fullmatch(i.get('product','')) if i['bus']=='usb' else re.fullmatch(r'0x[0-9a-f]{4}',i.get('product',''))):raise ValueError('Unsafe device product identifier')
   if i['bus']=='usb' and (not isinstance(i.get('serial'),str) or (i['serial'] and not re.fullmatch(r'[a-zA-Z0-9._+:-]{1,80}',i['serial']))):raise ValueError('Unsafe device serial identifier')
 state={'_managed':'ULPM NATIVE','version':2,'policies':allrecs}
 staged={STATE:json.dumps(state,sort_keys=True,indent=2)+'\n',PUBLIC:json.dumps({'_managed':MARKER,'version':2,'policies':[{key:r[key] for key in ('kind','path','value')} for r in allrecs]},sort_keys=True,indent=2)+'\n',UDEV:render_udev(allrecs),AUDIO:render_audio(allrecs)}
 if any(r['kind']=='wifi_global' for r in allrecs):staged[WIFI_DEFAULT]=render_wifi_default(allrecs)
 # Snapshot managed files in memory for rollback. No changes to other users' files.
 backups={p:(p.read_bytes(),stat.S_IMODE(p.stat().st_mode)) if p.exists() else None for p in staged}
 def rollback_files():
  errors=[]
  for p,original in backups.items():
   try:
    if original is None:
     if p.exists():p.unlink()
    else:
     data,mode=original
     atomic(p,data.decode('utf-8'))
     os.chmod(p,mode)
   except Exception as e:errors.append(p.name+': '+str(e)[:60])
  return errors
 try:
  for p,content in staged.items():atomic(p,content)
  # Persist the saved Wi-Fi profile without connecting/disconnecting.
  # This applies the next time NetworkManager activates that connection.
  updated_nm=[]
  for rec in recs:
   if rec['kind']=='wifi_profile':
    uuid=rec['path']
    old=cmd(['/usr/bin/nmcli','-g','802-11-wireless.powersave','connection','show',uuid],8)
    m=re.fullmatch(r'([0-3])(?:\s+\([^\r\n]{1,60}\))?',old)
    if not m:raise ValueError('Cannot back up this Wi-Fi preference')
    old=m.group(1)
    new={'on':'3','off':'2','default':'0','ignore':'1'}[rec['value']]
    cmd(['/usr/bin/nmcli','connection','modify',uuid,'802-11-wireless.powersave',new],10)
    updated_nm.append((uuid,old))
   if rec['kind']=='wifi':
    uuid=rec['identity']['uuid']
    old=cmd(['/usr/bin/nmcli','-g','802-11-wireless.powersave','connection','show',uuid],8)
    m=re.fullmatch(r'([0-3])(?:\s+\([^\r\n]{1,60}\))?',old)
    if not m:raise ValueError('Cannot back up this Wi-Fi preference')
    old=m.group(1)
    cmd(['/usr/bin/nmcli','connection','modify',uuid,'802-11-wireless.powersave','3' if rec['value']=='on' else '2'],10)
    updated_nm.append((uuid,old))
  # Apply live changes using the same independent, restrictive kernel worker.
  live=[rec for rec in changes if rec['kind'] not in ('wifi_profile','wifi_global') and rec['value']!=rec['expected']]
  if live:
   proc=subprocess.run([PYTHON,'-I','-c',LIVE_SOURCE],input=json.dumps(live),capture_output=True,text=True,timeout=150)
   if proc.returncode or not json.loads(proc.stdout).get('ok'):raise RuntimeError('Linux rejected the requested live setting: '+(proc.stdout or proc.stderr)[:150])
   live_completed=True
  udevadm='/usr/bin/udevadm'
  if any(r['kind']=='runtime' for r in recs) and Path(udevadm).is_file():cmd([udevadm,'control','--reload'],8)
  respond(True,'Saved in native Linux configuration; ULPM does not run at startup.')
 except Exception as exc:
  # The live helper already rolls back partial operations; if a *later* step
  # fails, explicitly undo a successfully completed live transaction as well.
  errors=[]
  if locals().get('live_completed'):
   reverse=[{'kind':r['kind'],'path':r['path'],'value':r['expected'],'expected':r['value']} for r in live]
   try:
    undo=subprocess.run([PYTHON,'-I','-c',LIVE_SOURCE],input=json.dumps(reverse),capture_output=True,text=True,timeout=150)
    if undo.returncode or not json.loads(undo.stdout).get('ok'):errors.append('live power settings')
   except Exception:errors.append('live power settings')
  errors.extend(rollback_files())
  try:
   for uuid,old in reversed(locals().get('updated_nm',[])):
    cmd(['/usr/bin/nmcli','connection','modify',uuid,'802-11-wireless.powersave',old],10)
  except Exception as nmexc:errors.append('NetworkManager rollback: '+str(nmexc)[:100])
  if errors:raise RuntimeError(str(exc)+'; rollback needs attention: '+', '.join(errors))
  raise
try:
 main()
except Exception as exc:
 respond(False,str(exc))
'''

from .privileged import WORKER_SOURCE
NATIVE_WORKER_SOURCE = NATIVE_WORKER_SOURCE.replace('__LIVE_SOURCE__',repr(WORKER_SOURCE))


def run_persisted_transaction(plan: list[dict[str,str]], records: list[dict], *, simulate: bool=False) -> tuple[bool,str]:
    if not plan or len(plan)!=len(records):
        return False,'Every setting needs native configuration support.'
    if simulate:
        return True,'Test mode: no changes made.'
    python = '/usr/bin/python3'
    if not Path(python).is_file():
        return False,'System Python not found.'
    if os.geteuid()!=0 and not shutil.which('pkexec'):
        return False,'Administrator authorization is unavailable.'
    cmd = (['pkexec'] if os.geteuid()!=0 else [])+[python,'-I','-c',NATIVE_WORKER_SOURCE]
    try:
        proc=subprocess.run(cmd,input=json.dumps({'changes':plan,'records':records}),capture_output=True,text=True,timeout=240)
    except (OSError,subprocess.TimeoutExpired) as exc:
        return False,'Native configuration could not be verified: '+str(exc)
    if proc.returncode:
        return False,'Administrator authorization was cancelled or failed.' if proc.returncode in (126,127) else (proc.stderr or 'System helper failed')[:300]
    try:
        result=json.loads(proc.stdout.strip())
        return result.get('ok') is True,str(result.get('message',''))[:700]
    except (ValueError,TypeError):
        return False,'No valid confirmation from the system helper.'
