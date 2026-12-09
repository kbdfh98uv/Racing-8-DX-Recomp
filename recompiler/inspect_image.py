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
MAX_NAME_BYTES = 64 * 1024 * 1024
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
        self._name_bytes=0
        prev = 0
        for s in self.segments:
            require(s.memsz >= len(s.data) and s.va >= prev and s.va <= U64-s.memsz, 'invalid/overlapping mapped segments')
            prev = s.va+s.memsz
        require(sum(s.memsz for s in self.segments) <= LIMIT, 'mapped image exceeds limit')
        require(any('x' in s.flags and s.va <= entry and entry+4 <= s.va+len(s.data) for s in segments) and entry%4 == 0, 'entry outside executable bytes')
    def read(self, va, size):
        require(0<=va<=U64 and 0<=size<=U64-va,'invalid virtual read range')
        for s in self.segments:
            if va >= s.va and va-s.va <= len(s.data) and size <= len(s.data)-(va-s.va):
                return s.data[va-s.va:va-s.va+size]
        raise ImageError(f'unbacked virtual range {va:#x}+{size:#x}')
    def symbol_table(self, data, strings, extended=None):
        require(len(data)%24 == 0 and len(data)//24 <= MAX_RECORDS, 'invalid symbol table length')
        require(bool(strings) and strings[0]==0 and strings[-1]==0,'invalid symbol string table')
        if extended is not None:
            require(len(extended)==4*(len(data)//24),'invalid extended symbol section table size')
        result=[]; cache={}
        for i,(name, info, other, shndx, value, size) in enumerate(struct.iter_unpack('<IBBHQQ', data)):
            # Bound both scanning and report amplification from repeated offsets.
            require(0<=name<len(strings),'string offset outside table')
            if name not in cache:
                budget=MAX_NAME_BYTES-self._name_bytes
                terminator=strings.find(b'\0',name,min(len(strings),name+budget+1))
                require(terminator>=0,'unterminated or oversized symbol name')
                raw=strings[name:terminator]
                # Surrogateescape is reversible, unlike backslashreplace.
                cache[name]=(raw.decode('utf-8','surrogateescape'),len(raw))
            label,n=cache[name]
            self._name_bytes+=n
            require(self._name_bytes<=MAX_NAME_BYTES,'symbol name byte budget exceeded')
            ext=unpack('<I',extended,4*i)[0] if extended is not None else 0
            require(shndx==0xffff or ext==0,'unexpected extended symbol section index')
            record=dict(name=label,value=value,size=size,binding=info>>4,type=info&15,
                        visibility=other&3,section=shndx,defined=shndx!=0)
            if shndx==0xffff:
                require(extended is not None and ext>0,'missing extended symbol section index')
                # Preserve the escape value for existing conservative consumers.
                record['extended_section_index']=ext
            result.append(record)
        return result
    def rela_table(self, data, syms, source, symbol_base=0):
        require(len(data)%24==0 and len(data)//24 <= MAX_RECORDS, 'invalid RELA length')
        for target, info, addend in struct.iter_unpack('<QQq',data):
            idx=info>>32
            self.append_relocation(target,info&0xffffffff,idx,addend,syms,source,symbol_base)
    def implicit_addend(self, target):
        # The initial mapped word includes zero-filled BSS, not arbitrary file bytes.
        require(target%8==0,'unaligned implicit relocation destination')
        for s in self.segments:
            if s.va<=target and target+8<=s.va+s.memsz:
                off=target-s.va
                return int.from_bytes(s.data[off:off+8].ljust(8,b'\0'),'little',signed=True)
        raise ImageError('implicit relocation destination outside image')
    def append_relocation(self,target,typ,idx,addend,syms,source,symbol_base=0):
        require(len(self.relocations)<MAX_RECORDS,'too many image relocations')
        require(idx<len(syms) or idx==0,'relocation symbol index outside table')
        self.relocations.append(dict(target=target,type=typ,
            symbol_index=idx+symbol_base if idx else 0,
            symbol=syms[idx]['name'] if idx else '',addend=addend,source=source))
    def rel_table(self,data,syms,source,symbol_base=0):
        require(len(data)%16==0 and len(data)//16<=MAX_RECORDS,'invalid REL length')
        for target,info in struct.iter_unpack('<QQ',data):
            typ,idx=info&0xffffffff,info>>32
            # Only full-word implicit addends. Instruction-field and other
            # relocation classes need their own verified extraction semantics.
            require(typ in (0,257,1025,1026,1027),f'unsupported implicit REL type {typ}')
            require(typ!=1027 or idx==0,'RELATIVE relocation with symbol')
            # AAELF64 5.7.15: the initial JUMP_SLOT value is a linker stub,
            # not the symbol's addend. Validate the location but use zero.
            initial=self.implicit_addend(target) if typ else 0
            addend=0 if typ==1026 else initial
            self.append_relocation(target,typ,idx,addend,syms,source,symbol_base)
    def relr_table(self,data,source):
        require(len(data)%8==0 and len(data)//8<=MAX_RECORDS,'invalid RELR length')
        cursor=None
        for (word,) in struct.iter_unpack('<Q',data):
            if not word&1:
                require(word%8==0 and word<=U64-8,'invalid RELR address')
                require(cursor is None or word>=cursor,'nonmonotonic RELR address')
                self.append_relocation(word,1027,0,self.implicit_addend(word),[],source)
                cursor=word+8
            else:
                require(cursor is not None,'RELR bitmap before address')
                require(cursor<=U64-63*8,'RELR bitmap address overflow')
                bitmap=word>>1
                while bitmap:
                    bit=(bitmap&-bitmap).bit_length()-1
                    target=cursor+8*bit
                    self.append_relocation(target,1027,0,self.implicit_addend(target),[],source)
                    bitmap &= bitmap-1
                cursor+=63*8
    def dynamic_table(self, va, max_bytes):
        # A large enclosing segment is valid; cap the number of records,
        # not the size of the tail after a legitimate DT_NULL terminator.
        tags={}
        for off in range(0,min(max_bytes//16,MAX_RECORDS)*16,16):
            tag,value=unpack('<qQ',self.read(va+off,16))
            if tag==0: return tags
            self.dynamic.append(dict(tag=tag,value=value))
            if tag in (2,4,5,6,7,8,9,10,11,17,18,19,20,23,35,36,37,0x6ffffef5):
                require(tag not in tags, 'duplicate dynamic table tag')
            tags[tag]=value
        raise ImageError('unterminated dynamic table')
    def dynamic_relocations(self,tags,syms):
        for tag,entry in ((9,24),(19,16),(37,8)):
            require(tags.get(tag,entry)==entry,'invalid relocation entry size')
        ranges=[]
        for start,size,label,entry in relocation_ranges(tags):
            require(all(start+size<=a or start>=b for a,b in ranges),'overlapping relocation tables')
            ranges.append((start,start+size))
            data=self.read(start,size)
            if entry==24:self.rela_table(data,syms,label)
            elif entry==16:self.rel_table(data,syms,label)
            else:self.relr_table(data,label)
    def report(self):
        entries={self.entry}
        entries.update(s['value'] for s in self.symbols if s['defined'] and s['type']==2 and s['value']%4==0 and any('x' in seg.flags and seg.va<=s['value'] and s['value']+4<=seg.va+len(seg.data) for seg in self.segments))
        return dict(function_entries=sorted(entries),format=self.kind, machine='aarch64', entry=self.entry,
                    segments=[dict(name=s.name,va=s.va,file_size=len(s.data),memory_size=s.memsz,flags=s.flags,sha256=hashlib.sha256(s.data).hexdigest()) for s in self.segments],
                    symbols=self.symbols,relocations=self.relocations,dynamic=self.dynamic)

def relocation_ranges(tags):
    # Android APS2 and authenticated RELR are different encodings. Do not
    # silently produce an empty relocation list for an unimplemented format.
    require(not any(t in tags for t in (0x6000000f,0x60000010,0x60000011,0x60000012,
                                        0x6fffe000,0x6fffe001,0x6fffe003,
                                        0x70000012,0x70000013,0x70000014)),
            'unsupported packed/platform relocation table')
    for addr,size,label,entry in ((7,8,'rela',24),(17,18,'rel',16),(36,35,'relr',8),(23,2,'jmprel',0)):
        if addr not in tags and size not in tags:continue
        require(addr in tags and size in tags,'incomplete dynamic relocation metadata')
        n=tags[size]
        if label=='jmprel':
            require(tags.get(20) in (7,17),'invalid DT_PLTREL')
            entry=24 if tags[20]==7 else 16
        require(n<=LIMIT and n%entry==0 and tags[addr]<=U64-n,'invalid dynamic relocation range')
        if n:yield tags[addr],n,label,entry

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
    tags={}
    im.nso_mod0_link=None
    if mod_off:
        magic,dyn=unpack('<4si',im.read(mod,8))
        require(magic==b'MOD0','invalid MOD0 magic')
        dynamic=mod+dyn
        containing=next((s for s in segments if s.va<=dynamic<s.va+len(s.data)),None)
        require(containing is not None,'MOD0 dynamic table outside image')
        tags=im.dynamic_table(dynamic, len(containing.data)-(dynamic-containing.va))
        im.nso_mod0_link=(mod,dynamic)
    stro,strn,symo,symn=unpack('<IIII',buf,0x90)
    if strn or symn:
        require(strn>0 and symn>0,'incomplete NSO header symbol metadata')
        strings=bytes(span(ro.data,stro,strn)); syms=bytes(span(ro.data,symo,symn))
        require(strings[0]==0 and strings[-1]==0,'invalid NSO dynamic string table')
        require(tags.get(5,ro.va+stro)==ro.va+stro and tags.get(6,ro.va+symo)==ro.va+symo,'dynamic symbol metadata disagrees with NSO header')
        require(tags.get(10,strn)==strn and tags.get(11,24)==24,'invalid dynamic symbol metadata')
        im.symbols=im.symbol_table(syms,strings)
        if 4 in tags:require(sysv_symbol_count(im,tags[4])==len(im.symbols),'NSO SysV hash symbol count disagrees with header')
        if 0x6ffffef5 in tags:require(gnu_symbol_count(im,tags)==len(im.symbols),'NSO GNU hash symbol count disagrees with header')
        im.dynamic_relocations(tags,im.symbols)
    elif tags:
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
    require(flags==0,'unsupported AArch64 ELF flags')
    # ELF extended counts use fields of section header zero.
    if phnum==0xffff or (shoff and shnum==0) or shstr==0xffff:
        require(shoff and shsize==64,'missing ELF extended numbering section')
        zero=unpack('<IIQQQQIIQQ',buf,shoff)
        require(zero[1]==0,'invalid ELF section zero')
        if phnum==0xffff:phnum=zero[7]
        if shnum==0:shnum=zero[5]
        if shstr==0xffff:shstr=zero[6]
        require(shnum>0,'invalid extended section count')
    require(phsize==56 and 0<phnum<=MAX_RECORDS and phoff>=64,'invalid ELF program headers')
    span(buf,phoff,phnum*phsize)
    if shoff or shnum:
        require(shoff>=64 and 0<shnum<=MAX_RECORDS and shsize==64 and shstr<shnum,'invalid ELF section numbering')
        span(buf,shoff,shnum*shsize)
    else:
        require(shstr==0,'sectionless ELF has string table index')
    segments=[]; dynamic=None; mapped=0
    for i in range(phnum):
        t,f,off,va,pa,filesz,memsz,align=unpack('<IIQQQQQQ',buf,phoff+i*phsize)
        if t==1:
            require(filesz<=memsz<=LIMIT and (align<=1 or align&(align-1)==0 and va%align==off%align),'invalid PT_LOAD')
            require(memsz<=LIMIT-mapped,'mapped ELF exceeds limit');mapped+=memsz
            segments.append(Segment(f'load{i}',va,bytes(span(buf,off,filesz)),memsz,''.join(c for bit,c in ((4,'r'),(2,'w'),(1,'x')) if f&bit)))
        elif t==2:
            require(dynamic is None,'duplicate PT_DYNAMIC')
            require(0<filesz<=memsz<=LIMIT and filesz%16==0,'invalid PT_DYNAMIC size')
            dynamic=(va,filesz,off)
    im=Image('ELF64',entry,segments)
    tags={}
    if dynamic:
        va,n,off=dynamic
        require(im.read(va,n)==span(buf,off,n),'PT_DYNAMIC file bytes disagree with mapped bytes')
        tags=im.dynamic_table(va,n)
    for tag,entry_size in ((9,24),(19,16),(37,8)):
        require(tags.get(tag,entry_size)==entry_size,'invalid relocation entry size')
    if shoff or shnum:
        sections=[unpack('<IIQQQQIIQQ',buf,shoff+i*shsize) for i in range(shnum)]
        require(sections[0][1]==0,'invalid ELF section zero')
        tables={}; symbol_bases={}; section_ranges={}; extended={}
        for i,s in enumerate(sections):
            _,t,_,_,off,n,link,_,_,entsize=s
            if t==18: # SHT_SYMTAB_SHNDX
                require(entsize==4 and link<shnum and sections[link][1] in (2,11) and link not in extended,'invalid extended symbol section table link')
                extended[link]=span(buf,off,n)
        for i,s in enumerate(sections):
            _,t,_,_,off,n,link,_,_,entsize=s
            if t in (2,11):
                require(entsize==24 and link<shnum and sections[link][1]==3,'invalid ELF symbol table link')
                require(n%24==0 and n//24<=MAX_RECORDS-len(im.symbols),'too many image symbols')
                strings=bytes(span(buf,sections[link][4],sections[link][5]));tables[i]=im.symbol_table(span(buf,off,n),strings,extended.get(i));symbol_bases[i]=len(im.symbols);im.symbols.extend(tables[i])
                require(all(s.get('extended_section_index',0)<shnum for s in tables[i]),'extended symbol section index outside table')
        dynamic_symbols=None
        if any(t in tags for t in (4,5,6,10,11,0x6ffffef5)):
            require(all(t in tags for t in (5,6,10,11)) and tags[11]==24,
                    'incomplete dynamic ELF symbol metadata')
            matches=[i for i,s in enumerate(sections) if s[1]==11 and s[3]==tags[6]]
            require(len(matches)==1,'dynamic ELF symbol table lacks matching section')
            dynamic_symbols=matches[0]
            section=sections[dynamic_symbols]
            strings=sections[section[6]]
            require(strings[3]==tags[5] and strings[5]==tags[10],
                    'dynamic ELF string table disagrees with section')
            require(im.read(section[3],section[5])==span(buf,section[4],section[5]) and
                    im.read(strings[3],strings[5])==span(buf,strings[4],strings[5]),
                    'dynamic ELF symbol/string bytes disagree with section')
            count=len(tables[dynamic_symbols])
            if 4 in tags:require(sysv_symbol_count(im,tags[4])==count,'ELF SysV hash symbol count disagrees with section')
            if 0x6ffffef5 in tags:require(gnu_symbol_count(im,tags)==count,'ELF GNU hash symbol count disagrees with section')
        for i,s in enumerate(sections):
            _,t,_,_,off,n,link,_,_,entsize=s
            if t in (0x60000001,0x60000002,0x6fffff00,0x70000004):
                raise ImageError('unsupported packed/platform relocation section')
            if t in (4,9,19):
                entry_size={4:24,9:16,19:8}[t]
                require(entsize==entry_size,'invalid ELF relocation section entry size')
                data=span(buf,off,n)
                if t==19:
                    require(link==0,'invalid ELF RELR section link')
                    im.relr_table(data,f'section{i}')
                else:
                    require(link in tables,'invalid ELF relocation section link')
                    fn=im.rela_table if t==4 else im.rel_table
                    fn(data,tables[link],f'section{i}',symbol_bases[link])
                key=(s[3],n,entry_size)
                section_ranges.setdefault(key,[]).append((off,link))
        ranges=[]
        for addr,size,label,entry_size in relocation_ranges(tags):
            matches=section_ranges.get((addr,size,entry_size),[])
            require(len(matches)==1,'dynamic ELF relocation lacks matching section or is ambiguous')
            off,link=matches[0]
            require(im.read(addr,size)==span(buf,off,size),'dynamic ELF relocation bytes disagree with section')
            if entry_size!=8 and dynamic_symbols is not None:
                require(link==dynamic_symbols,'dynamic ELF relocation links wrong symbol table')
            require(all(addr+size<=a or addr>=b for a,b in ranges),'overlapping relocation tables')
            ranges.append((addr,addr+size))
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
