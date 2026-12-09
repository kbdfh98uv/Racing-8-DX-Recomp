# SPDX-License-Identifier: GPL-3.0-or-later
"""Strict offline NSO MOD0 / DWARF FDE and Itanium LSDA entry inventory.

Supports the observed little-endian 32-bit .eh_frame_hdr table encoding and
zR/zPLR CIEs with signed PC-relative pointers. These are metadata-derived
entry candidates, not a runtime exception unwinder or proof of CFG closure.
"""
import struct
from inspect_image import require
from recover_targets import RelocationIndex, discover_plt_roots

MAX_FDES=500_000
MAX_RECORD=1<<20
MAX_CALL_SITES=1_000_000


def unwind_inventory(image):
    require(image.kind=='NSO0','unwind inventory requires NSO0')
    reloc=RelocationIndex(image.relocations)
    def readonly(va,n):
        require(n>=0 and any('r' in s.flags and 'w' not in s.flags and 'x' not in s.flags
                             and s.va<=va and va+n<=s.va+len(s.data) for s in image.segments),
                'unwind metadata outside read-only file-backed segment')
        require(not reloc.overlap(va,n),'relocated unwind metadata')
        return image.read(va,n)
    def executable(lo,hi):
        return lo%4==0 and hi%4==0 and any('x' in s.flags and s.va<=lo<hi<=s.va+len(s.data)
                                            for s in image.segments)
    def record(va):
        length,=struct.unpack('<I',readonly(va,4))
        require(4<=length<=MAX_RECORD,'unsupported unwind record length')
        return readonly(va,4+length)
    def uleb(buf,p):
        value=0
        for shift in range(0,64,7):
            require(p<len(buf),'truncated unwind ULEB128')
            byte=buf[p];p+=1;value|=(byte&127)<<shift
            if byte<128:
                require(value<1<<64,'unwind ULEB128 overflow')
                return value,p
        require(False,'unwind ULEB128 overflow')
    # NSO lacks an explicit ELF entry; the MOD0 displacement is at text+4.
    require(executable(image.entry,image.entry+8) and not reloc.overlap(image.entry+4,4),
            'invalid MOD0 pointer')
    mod=image.entry+struct.unpack('<i',image.read(image.entry+4,4))[0]
    # MOD0 itself can reside in text. Do not accept relocated header bytes.
    require(not reloc.overlap(mod,28),'relocated MOD0 header')
    raw=image.read(mod,28)
    require(raw[:4]==b'MOD0','missing MOD0 unwind metadata')
    start,end=struct.unpack_from('<ii',raw,16);hdr=mod+start;end=mod+end
    require(end>=hdr+12,'invalid eh_frame_hdr range')
    header=readonly(hdr,12)
    require(header[:4]==b'\x01\x1b\x03\x3b','unsupported eh_frame_hdr encoding')
    frame=hdr+4+struct.unpack_from('<i',header,4)[0]
    count,=struct.unpack_from('<I',header,8)
    require(count<=MAX_FDES and end-hdr==12+count*8,'invalid eh_frame_hdr table size')
    table=readonly(hdr+12,count*8)
    require(frame>=end,'eh_frame precedes header table')
    cies={};ranges=[];pads=set();calls=0;lsda_count=0;previous=-1
    for off,fde_off in struct.iter_unpack('<ii',table):
        lo=hdr+off;fde=hdr+fde_off
        require(lo>previous and fde>=frame,'unsorted or invalid unwind table entry');previous=lo
        data=record(fde)
        require(len(data)>=17,'truncated FDE')
        cie_delta,loc,size=struct.unpack_from('<Iii',data,4)
        cie=fde+4-cie_delta
        require(cie_delta>4 and frame<=cie<fde,'invalid FDE CIE reference')
        if cie not in cies:
            c=record(cie)
            require(cie+len(c)<=fde and c[4:8]==bytes(4) and c[8:9]==b'\x01','unsupported CIE')
            # Exact augmentation prefixes for the supported ABI subset.
            if c[9:17]==b'zR\0\x01\x7c\x1e\x01\x1b':cies[cie]=False
            elif (c[9:19]==b'zPLR\0\x01\x7c\x1e\x0b\x9c' and len(c)>=29
                  and c[27:29]==b'\x1c\x1b'):cies[cie]=True
            else:require(False,'unsupported CIE augmentation')
        hi=lo+size
        require(lo==fde+8+loc and executable(lo,hi),'invalid FDE executable range')
        ranges.append((lo,hi))
        aug,p=uleb(data,16)
        require(p+aug<=len(data),'truncated FDE augmentation')
        if not cies[cie]:
            require(aug==0,'unexpected zR FDE augmentation');continue
        require(aug==8,'unsupported LSDA pointer encoding')
        displacement,=struct.unpack_from('<q',data,p)
        if displacement==0:continue
        lsda=fde+p+displacement;lsda_count+=1
        # Only read as far as the containing read-only segment permits; the
        # call-site table length and type-table base supply tighter bounds.
        seg=next((s for s in image.segments if 'r' in s.flags and 'w' not in s.flags and 'x' not in s.flags
                  and s.va<=lsda<s.va+len(s.data)),None)
        require(seg is not None,'LSDA outside read-only data')
        buf=image.read(lsda,min(MAX_RECORD,seg.va+len(seg.data)-lsda))
        require(buf[:2]==b'\xff\x9c','unsupported LSDA LPStart/type encoding')
        type_delta,p=uleb(buf,2);type_base=p+type_delta
        require(type_base<=len(buf) and p<len(buf) and buf[p]==3,'unsupported LSDA call-site encoding')
        length,p=uleb(buf,p+1);stop=p+length
        require(stop<=type_base and stop<=len(buf),'invalid LSDA call-site bounds')
        readonly(lsda,stop)
        last_end=0
        while p<stop:
            require(p+12<=stop,'truncated LSDA call site')
            begin,n,landing=struct.unpack_from('<III',buf,p);p+=12
            _,p=uleb(buf,p)
            calls+=1
            require(calls<=MAX_CALL_SITES and p<=stop and begin>=last_end and begin+n<=size
                    and begin%4==0 and n%4==0,'invalid LSDA call site')
            last_end=begin+n
            if landing:
                require(landing<size and executable(lo+landing,lo+landing+4),'invalid LSDA landing pad')
                pads.add(lo+landing)
    return dict(fde_ranges=ranges,landing_pads=sorted(pads),fde_count=len(ranges),
                cie_count=len(cies),lsda_count=lsda_count,call_site_count=calls)


def embedded_root_inventory(image):
    """One source of validated embedded entry candidates for audit and build."""
    info=unwind_inventory(image)
    info['fde_roots']={lo for lo,_ in info['fde_ranges']}
    info['plt_roots']=discover_plt_roots(image)
    return info
