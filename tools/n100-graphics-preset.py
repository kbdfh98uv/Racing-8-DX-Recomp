#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit, offline graphics preset for an existing dedicated N100 profile."""
import argparse
import os
from pathlib import Path
import tempfile

def regular(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f'Not a regular configuration file: {path}')
    return path.read_text() if path.exists() else ''

def overlay(text, quality, fast=False):
    values=dict(upscaler='fsr1', quality=str(quality), resolution='1', graphics='1',
                sharpness='0' if fast else '1', present='1', framegen='off', hdr='0', jitter='0',
                ultra='0', fps='1', speed_percent='100')
    # The renderer uses the last occurrence; replace all target occurrences.
    lines=[line for line in text.splitlines() if line.partition('=')[0] not in values]
    return '\n'.join(lines+[f'{k}={v}' for k,v in values.items()])+'\n'

def normal_speed(text):
    # Preserve unrelated settings; Qt INI uses explicit default=false flags.
    values={'use_speed_limit':'true','use_speed_limit\\default':'false',
            'speed_limit':'100','speed_limit\\default':'false'}
    lines=text.splitlines()
    headers=[i for i,l in enumerate(lines) if l.strip()=='[Core]']
    if len(headers)>1:raise ValueError('Duplicate Core sections')
    if not headers:
        lines+=['','[Core]']
        start=len(lines)-1
    else:start=headers[0]
    end=next((i for i in range(start+1,len(lines)) if lines[i].strip().startswith('[')),len(lines))
    body=[l for l in lines[start+1:end] if l.partition('=')[0].strip() not in values]
    lines[start+1:end]=body+[f'{k}={v}' for k,v in values.items()]
    return '\n'.join(lines)+'\n'

def atomic(path, text):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(text);f.flush();os.fsync(f.fileno())
            os.replace(tmp,path)
        finally:tmp.unlink(missing_ok=True)

def apply(profile, quality, fast=False):
    if profile.is_symlink() or not profile.is_dir():
        raise ValueError('Existing private profile required')
    marker=profile/'.kart-validated-engine'
    if marker.is_symlink() or not marker.is_file():
        raise ValueError('Validated dedicated profile required; run setup first')
    config=profile/'config';root=config/'kartrecomp'
    if any(p.is_symlink() or not p.is_dir() for p in (config,root)):
        raise ValueError('Existing non-symlink configuration directory required')
    if (root/'storage.txt').exists() or (root/'storage.txt').is_symlink():
        raise ValueError('Storage override is not supported')
    ov=root/'kartrecomp_overlay.ini';ini=root/'sdl2-config.ini'
    old_ov=regular(ov);old_ini=regular(ini)
    new_ov=overlay(old_ov,quality,fast)
    # If the engine has not created an INI yet, do not replace its defaults.
    new_ini=normal_speed(old_ini) if ini.exists() else None
    if new_ini is not None and new_ini!=old_ini:atomic(ini,new_ini)
    if new_ov!=old_ov:atomic(ov,new_ov)
    print(f'Preset: 720p output / {360 if quality==4 else 240}p internal, FSR1, FG off, 100% speed.')
    print('Sharpening: off (EASU only)' if fast else 'Sharpening: low (EASU + RCAS)')
    print('Settings saved; actual image quality, speed and FPS require runtime verification.')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('profile',type=Path)
    p.add_argument('quality',type=int,choices=(4,5))
    p.add_argument('--fast',action='store_true',help='disable optional RCAS sharpening')
    a=p.parse_args()
    try:apply(a.profile,a.quality,a.fast)
    except (OSError,ValueError) as e:p.exit(2,f'{e}\n')

if __name__=='__main__':main()
