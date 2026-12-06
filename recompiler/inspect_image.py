#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent, bounded AArch64 NSO/ELF reader. No guest execution."""
import argparse
import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path

LIMIT = 512 * 1024 * 1024
MAX_RECORDS = 1_000_000
U64 = (1 << 64) - 1

class ImageError(ValueError):
    pass

def require(ok, why):
    if not ok:
        raise ImageError(why)

def span(buf, off, size):
    require(0 <= off <= len(buf) and 0 <= size <= len(buf)-off, 'file range outside input')
    return memoryview(buf)[off:off+size]

def unpack(fmt, buf, off=0):
    return struct.unpack(fmt, span(buf, off, struct.calcsize(fmt)))

def string(buf, off):
    require(0 <= off < len(buf), 'string offset outside table')
    end = buf.find(b'\0', off)
    require(end >= 0, 'unterminated string')
    return buf[off:end].decode('utf-8', 'backslashreplace')

def lz4(src, expected):
    """Raw LZ4 block, overlapping match copies, exact output length."""
    require(0 <= expected <= LIMIT, 'LZ4 size exceeds limit')
    out = bytearray(); i = 0
    def length(n):
        nonlocal i
        if n == 15:
            while True:
                require(i < len(src), 'truncated LZ4 length')
                x = src[i]; i += 1; n += x
                require(n <= expected, 'LZ4 length exceeds output')
                if x != 255: break
        return n
    while i < len(src):
        token = src[i]; i += 1
        n = length(token >> 4)
        require(n <= len(src)-i and n <= expected-len(out), 'invalid LZ4 literals')
        out.extend(src[i:i+n]); i += n
        if i == len(src): break
        require(i+2 <= len(src), 'truncated LZ4 offset')
        distance = src[i] | (src[i+1] << 8); i += 2
        require(0 < distance <= len(out), 'invalid LZ4 match offset')
        n = length(token & 15)+4
        require(n <= expected-len(out), 'LZ4 match exceeds output')
        # Repeat the existing period in bounded chunks (also handles overlap).
        pattern = bytes(out[-distance:]); q, r = divmod(n, distance)
        out.extend(pattern*q); out.extend(pattern[:r])
    require(len(out) == expected, 'LZ4 output size mismatch')
    return bytes(out)

@dataclass
class Segment:
    name: str
    va: int
    data: bytes
    memsz: int
    flags: str

class Image:
    def __init__(self, kind, entry, segments):
        self.kind, self.entry = kind, entry
        self.segments = sorted(segments, key=lambda s:s.va)
        self.symbols, self.relocations, self.dynamic = [], [], []
        prev = 0
        for s in self.segments:
            require(s.memsz >= len(s.data) and s.va >= prev and s.va <= U64-s.memsz, 'invalid/overlapping mapped segments')
            prev = s.va+s.memsz
        require(sum(s.memsz for s in self.segments) <= LIMIT, 'mapped image exceeds limit')
        require(any('x' in s.flags and s.va <= entry < s.va+len(s.data) for s in segments) and entry%4 == 0, 'entry outside executable bytes')
    def read(self, va, size):
        for s in self.segments:
            if va >= s.va and va-s.va <= len(s.data) and size <= len(s.data)-(va-s.va):
                return s.data[va-s.va:va-s.va+size]
        raise ImageError(f'unbacked virtual range {va:#x}+{size:#x}')
    def symbol_table(self, data, strings):
        require(len(data)%24 == 0 and len(data)//24 <= MAX_RECORDS, 'invalid symbol table length')
        result=[]
        for name, info, other, shndx, value, size in struct.iter_unpack('<IBBHQQ', data):
            result.append(dict(name=string(strings,name), value=value, size=size, binding=info>>4, type=info&15, visibility=other&3, section=shndx, defined=shndx!=0))
        return result
    def rela_table(self, data, syms, source, symbol_base=0):
        require(len(data)%24==0 and len(data)//24 <= MAX_RECORDS, 'invalid RELA length')
        for target, info, addend in struct.iter_unpack('<QQq',data):
            idx=info>>32
            require(idx<len(syms) or idx==0, 'relocation symbol index outside table')
            self.relocations.append(dict(target=target,type=info&0xffffffff,symbol_index=idx+symbol_base if idx else 0,symbol=syms[idx]['name'] if idx else '',addend=addend,source=source))
    def dynamic_table(self, va, max_bytes):
        require(max_bytes//16 <= MAX_RECORDS, 'dynamic table too large')
        tags={}
        for off in range(0,max_bytes-15,16):
            tag,value=unpack('<qQ',self.read(va+off,16))
            if tag==0: return tags
            self.dynamic.append(dict(tag=tag,value=value))
            if tag in (2,4,5,6,7,8,9,10,11,20,23,35,36,37,0x6ffffef5):
                require(tag not in tags, 'duplicate dynamic table tag')
            tags[tag]=value
        raise ImageError('unterminated dynamic table')
    def dynamic_relocations(self,tags,syms):
        require(not any(t in tags for t in (17,18,19,35,36,37)), 'REL/RELR not implemented')
        require(tags.get(9,24)==24, 'invalid DT_RELAENT')
        ranges=[]
        for addr,size,label in ((7,8,'rela'),(23,2,'jmprel')):
            if tags.get(size,0):
                require(addr in tags and tags[size]<=LIMIT,'missing relocation address/oversized table')
                if label=='jmprel': require(tags.get(20)==7,'PLT relocations are not RELA')
                start=tags[addr]; end=start+tags[size]
                require(all(end<=a or start>=b for a,b in ranges),'overlapping relocation tables')
                ranges.append((start,end));self.rela_table(self.read(start,tags[size]),syms,label)
    def report(self):
        entries={self.entry}
        entries.update(s['value'] for s in self.symbols if s['defined'] and s['type']==2 and s['value']%4==0 and any('x' in seg.flags and seg.va<=s['value']<seg.va+len(seg.data) for seg in self.segments))
        return dict(function_entries=sorted(entries),format=self.kind, machine='aarch64', entry=self.entry,
                    segments=[dict(name=s.name,va=s.va,file_size=len(s.data),memory_size=s.memsz,flags=s.flags,sha256=hashlib.sha256(s.data).hexdigest()) for s in self.segments],
                    symbols=self.symbols,relocations=self.relocations,dynamic=self.dynamic)

def parse_nso(buf):
    require(len(buf)>=0x100,'truncated NSO header')
    version,_,flags=unpack('<III',buf,4)
    require(version==0 and not flags&~0x3f,'unsupported NSO version/flags')
    segments=[]; file_ranges=[]; decoded=0
    for i,name in enumerate(('text','rodata','data')):
        fo,va,n,extra=unpack('<IIII',buf,0x10+16*i)
        packed,=unpack('<I',buf,0x60+4*i)
        length=packed if flags&(1<<i) else n
        require(n<=LIMIT-decoded and (i!=0 or n>=8 and n%4==0),'invalid decoded size');decoded+=n
        require(fo>=0x100 or not length,'segment overlaps NSO header')
        require(all(fo+length<=a or fo>=b for a,b in file_ranges) or not length,'overlapping NSO file segments')
        if length:file_ranges.append((fo,fo+length))
        raw=span(buf,fo,length)
        data=lz4(raw,n) if flags&(1<<i) else bytes(raw)
        if flags&(8<<i): require(hashlib.sha256(data).digest()==span(buf,0xa0+i*32,32),'NSO segment hash mismatch')
        segments.append(Segment(name,va,data,n+(extra if i==2 else 0),('rx','r','rw')[i]))
    text,ro,_=segments
    im=Image('NSO0',text.va,segments)
    mod_off,=unpack('<I',text.data,4)
    require(mod_off%4==0,'unaligned MOD0')
    mod=text.va+mod_off
    if mod_off:
        magic,dyn=unpack('<4si',im.read(mod,8))
        require(magic==b'MOD0','invalid MOD0 magic')
        dynamic=mod+dyn
        containing=next((s for s in segments if s.va<=dynamic<s.va+len(s.data)),None)
        require(containing is not None,'MOD0 dynamic table outside image')
        tags=im.dynamic_table(dynamic, len(containing.data)-(dynamic-containing.va))
        stro,strn,symo,symn=unpack('<IIII',buf,0x90)
        if strn or symn:
            strings=bytes(span(ro.data,stro,strn)); syms=bytes(span(ro.data,symo,symn))
            require(tags.get(5,ro.va+stro)==ro.va+stro and tags.get(6,ro.va+symo)==ro.va+symo,'dynamic symbol metadata disagrees with NSO header')
            require(tags.get(10,strn)==strn and tags.get(11,24)==24,'invalid dynamic symbol metadata')
            im.symbols=im.symbol_table(syms,strings)
            im.dynamic_relocations(tags,im.symbols)
        else:
            sectionless_dynamic(im,tags)
    return im

def sysv_symbol_count(im, addr):
    nbucket,nchain=unpack('<II',im.read(addr,8))
    require(0<nbucket<=MAX_RECORDS and 0<nchain<=MAX_RECORDS,
            'invalid DT_HASH counts')
    table=im.read(addr+8,4*(nbucket+nchain))
    require(all(i<nchain for (i,) in struct.iter_unpack('<I',table)),
            'DT_HASH index outside symbol table')
    return nchain

def gnu_symbol_count(im, tags):
    """Count GNU-hashed symbols without scanning beyond mapped metadata."""
    addr=tags[0x6ffffef5]
    nbucket,first,bloom_size,shift=unpack('<IIII',im.read(addr,16))
    require(0<nbucket<=MAX_RECORDS and 0<first<=MAX_RECORDS and
            0<bloom_size<=MAX_RECORDS and bloom_size&(bloom_size-1)==0
            and shift<32,'invalid GNU hash header')
    # A known subsequent table is a hard upper bound on the hash data.
    seg=next(s for s in im.segments if s.va<=addr and addr+16<=s.va+len(s.data))
    end=min([seg.va+len(seg.data)]+[tags[t] for t in (4,5,6,7,23)
                                   if t in tags and tags[t]>addr])
    bucket_addr=addr+16+8*bloom_size
    chain_addr=bucket_addr+4*nbucket
    require(chain_addr<=end,'GNU hash arrays outside bounds')
    buckets=im.read(bucket_addr,4*nbucket)
    starts=sorted(i for (i,) in struct.iter_unpack('<I',buckets) if i)
    if not starts:return first
    require(starts[0]==first and starts[-1]<MAX_RECORDS and
            len(set(starts))==len(starts),'invalid GNU hash bucket starts')
    # GNU hash groups consecutive symbols by bucket. Each nonempty
    # bucket ends exactly before the next group, with the low bit set.
    limit=min(MAX_RECORDS-first,(end-chain_addr)//4)
    require(starts[-1]-first<limit,'GNU hash bucket outside chains')
    chains=im.read(chain_addr,4*limit)
    group=0
    for index in range(limit):
        word,=unpack('<I',chains,4*index)
        terminal=bool(word&1)
        if group+1<len(starts):
            boundary=first+index+1==starts[group+1]
            require(terminal==boundary,'inconsistent GNU hash chain boundary')
            if boundary:group+=1
        elif terminal:return first+index+1
    raise ImageError('unterminated GNU hash chain')

def sectionless_dynamic(im, tags):
    """Read dynamic symbols from bounded SysV or GNU hash metadata."""
    require(tags.get(11,24)==24,'invalid DT_SYMENT')
    has_symbols=any(t in tags for t in (4,5,6,10,11,0x6ffffef5))
    if has_symbols:
        require(all(t in tags for t in (5,6,10,11)) and
                any(t in tags for t in (4,0x6ffffef5)),
                'sectionless dynamic symbols require hash and complete metadata')
        counts=[]
        if 4 in tags:counts.append(sysv_symbol_count(im,tags[4]))
        if 0x6ffffef5 in tags:counts.append(gnu_symbol_count(im,tags))
        require(len(set(counts))==1,'dynamic hash symbol counts disagree')
        require(0<tags[10]<=LIMIT,'invalid DT_STRSZ')
        strings=im.read(tags[5],tags[10])
        require(strings[0]==0 and strings[-1]==0,'invalid dynamic string table')
        im.symbols=im.symbol_table(im.read(tags[6],24*counts[0]),strings)
    im.dynamic_relocations(tags,im.symbols)

def parse_elf(buf):
    require(len(buf)>=64 and buf[4:7]==b'\x02\x01\x01','expected little-endian ELF64')
    typ,machine,version,entry,phoff,shoff,flags,ehsize,phsize,phnum,shsize,shnum,shstr=unpack('<HHIQQQIHHHHHH',buf,16)
    require(machine==183 and version==1 and typ in (2,3) and ehsize==64,'unsupported ELF type/machine')
    require(phsize==56 and 0<phnum<65535,'invalid ELF program headers')
    segments=[]; dynamic=None; mapped=0
    for i in range(phnum):
        t,f,off,va,pa,filesz,memsz,align=unpack('<IIQQQQQQ',buf,phoff+i*phsize)
        if t==1:
            require(filesz<=memsz<=LIMIT and (align<=1 or align&(align-1)==0 and va%align==off%align),'invalid PT_LOAD')
            require(memsz<=LIMIT-mapped,'mapped ELF exceeds limit');mapped+=memsz
            segments.append(Segment(f'load{i}',va,bytes(span(buf,off,filesz)),memsz,''.join(c for bit,c in ((4,'r'),(2,'w'),(1,'x')) if f&bit)))
        elif t==2:
            require(dynamic is None,'duplicate PT_DYNAMIC');dynamic=(va,filesz)
    im=Image('ELF64',entry,segments)
    tags=im.dynamic_table(*dynamic) if dynamic else {}
    require(not any(t in tags for t in (17,18,19,35,36,37)), 'ELF REL/RELR not implemented')
    if shoff or shnum:
        require(shoff and shnum and shsize==64 and shstr<shnum,'unsupported ELF section numbering')
        sections=[unpack('<IIQQQQIIQQ',buf,shoff+i*shsize) for i in range(shnum)]
        tables={}; symbol_bases={}; rela_ranges=set()
        for i,s in enumerate(sections):
            _,t,_,_,off,n,link,_,_,entsize=s
            if t in (2,11):
                require(entsize==24 and link<shnum and sections[link][1]==3,'invalid ELF symbol table link')
                strings=bytes(span(buf,sections[link][4],sections[link][5]));tables[i]=im.symbol_table(span(buf,off,n),strings);symbol_bases[i]=len(im.symbols);im.symbols.extend(tables[i])
        for i,s in enumerate(sections):
            _,t,_,_,off,n,link,_,_,entsize=s
            if t==4:
                require(entsize==24 and link in tables,'invalid ELF RELA link');im.rela_table(span(buf,off,n),tables[link],f'section{i}',symbol_bases[link])
                rela_ranges.add((s[3],n))
            elif t in (9,19): raise ImageError('ELF REL/RELR not implemented')
        for addr,size in ((7,8),(23,2)):
            if tags.get(size,0):
                require((tags.get(addr),tags[size]) in rela_ranges,'dynamic ELF RELA lacks matching section')
    elif dynamic:
        sectionless_dynamic(im,tags)
    return im

def parse(buf):
    require(len(buf)<=LIMIT,'input too large')
    if buf[:4]==b'NSO0':return parse_nso(buf)
    if buf[:4]==b'\x7fELF':return parse_elf(buf)
    raise ImageError('unknown image format')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('image',type=Path);a=p.parse_args()
    try:
        require(a.image.stat().st_size<=LIMIT,'input too large')
        print(json.dumps(parse(a.image.read_bytes()).report(),sort_keys=True,indent=2))
    except (OSError,ImageError) as exc:p.exit(2,f'inspect: {exc}\n')

if __name__=='__main__':main()
