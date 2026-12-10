#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare private NEGLIGENCE AOT input overlays against historical IPS files.

No archive source code is executed, and no original bytes or private addresses
are printed on success. Requires the full historical integration ZIP.
"""
import argparse
import io
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile, BadZipFile
from inspect_image import LIMIT, ImageError, parse, require
from flow_decode import decode_for_cfg
from negligence import Plan, MODULES, MAX_ARCHIVE, bounded_read, read_catalog, text_segment


def ips_text(text, patch):
    require(8 <= len(patch) <= 1<<20 and patch[:5] == b'PATCH', 'invalid IPS header/size')
    output=bytearray(text);i=5
    while True:
        require(i+3 <= len(patch), 'truncated IPS record')
        if patch[i:i+3]==b'EOF':
            require(i+3==len(patch),'unexpected IPS trailer');return bytes(output)
        require(i+5<=len(patch),'truncated IPS size')
        offset=int.from_bytes(patch[i:i+3],'big')-0x100
        size=int.from_bytes(patch[i+3:i+5],'big');i+=5
        if size:
            require(i+size<=len(patch),'truncated IPS data');data=patch[i:i+size];i+=size
        else:
            require(i+3<=len(patch),'truncated IPS RLE');size=int.from_bytes(patch[i:i+2],'big');data=patch[i+2:i+3]*size;i+=3
        require(size>0 and 0<=offset<=len(output)-size,'IPS write outside text')
        output[offset:offset+size]=data


def verify(archive_path,exefs):
    doc,_=read_catalog(archive_path)
    originals={m:bounded_read(Path(exefs)/m,LIMIT) for m in MODULES}
    text={m:text_segment(parse(raw)).data for m,raw in originals.items()}
    profiles=checks=words=0
    with ZipFile(io.BytesIO(bounded_read(archive_path,MAX_ARCHIVE))) as archive:
        infos=archive.infolist();require(len(infos)<=4096 and len({i.filename for i in infos})==len(infos),'invalid historical ZIP inventory')
        for profile in doc['profiles']:
            name=profile['name']
            if '30fps' in name.lower():continue
            plan=Plan(archive_path,name,exefs)
            require(name.count('/')==1,'invalid historical profile name')
            version,group=name.split('/')
            for m in MODULES:
                output=text_segment(plan.apply(m,originals[m],parse(originals[m]))).data
                candidates=[]
                for info in infos:
                    path=PurePosixPath(info.filename)
                    if not info.filename.startswith('history/'+version+'/') or path.suffix!='.ips' or path.stem.lower()!=doc['modules'][m]['build_id']:continue
                    if path.parent.name==group or (path.parent.name=='exefs' and path.parent.parent.name==group):candidates.append(info)
                if m in profile['modules']:
                    require(candidates,'missing historical IPS for profile/module')
                    for info in candidates:
                        require(info.file_size<=1<<20,'oversized historical IPS')
                        require(ips_text(text[m],archive.read(info))==output,'NEGLIGENCE/IPS text mismatch')
                        checks+=1
                    for row in profile['modules'][m]:
                        ins=decode_for_cfg(row['replacement'],doc['modules'][m]['text_rva']+row['rva'],guest_cpu='cortex-a57',hosted_system=True)
                        require(ins.op not in ('UNSUPPORTED','HOSTED_UNDEFINED'),'unlowerable replacement instruction')
                        words+=1
                else:require(output==text[m],'unselected module changed')
            profiles+=1
    require(all(bounded_read(Path(exefs)/m,LIMIT)==originals[m] for m in MODULES),'original NSO changed')
    return dict(profiles=profiles,ips_byte_for_byte_checks=checks,replacement_records_decoded=words,game_execution=False)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive',type=Path,required=True);p.add_argument('--exefs',type=Path,required=True);a=p.parse_args()
    try:print(json.dumps(verify(a.archive,a.exefs),sort_keys=True))
    except (OSError,ImageError,BadZipFile,KeyError,TypeError,ValueError) as exc:p.exit(2,f'NEGLIGENCE verification: {exc}\n')

if __name__=='__main__':main()
