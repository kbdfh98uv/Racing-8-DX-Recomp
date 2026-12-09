# SPDX-License-Identifier: GPL-3.0-or-later
"""Control-flow classification for valid A64 forms not yet lowered to C.

Do not mark an encoding as semantically implemented. This allows static
reachability to continue across known non-control instructions while the
native emitter still fails closed. No runtime decoding or execution.
"""
from aarch64 import Instruction, decode

def known_fallthrough(w):
    # Legal LD2/ST4 SP forms: retain fallthrough without claiming lowering.
    if w&0xbfe003e0 in (0x0c4003e0,0x0cc003e0,0x0c0003e0,0x0c8003e0):
        op=(w>>12)&15
        load=bool(w&(1<<22))
        if ((w&(1<<23) or not w&0x1f0000) and
                (w&(1<<30) or w&0xc00!=0xc00)):
            if op==8 and load:return 'LD2_SP'
            if op==0 and not load:return 'ST4_SP'

    if w&0xffffffe0==0xd53b0020:return 'MRS_CTR_EL0'
    if w&0xffffffe0==0xd53be020:return 'MRS_CNTPCT_EL0'
    if w==0xd5033f9f:return 'DSB_SY'
    if w&0xffc003e0==0xf98003e0 and w&31 in (0,3,16,19):return 'PRFM_UNSIGNED'
    if w&0xffffffe0==0xd50b7e20:return 'DC_CIVAC'
    if w&0xffffffe0==0xd50b7b20:return 'DC_CVAU'
    if w==0xd5033b9f:return 'DSB_ISH'
    if w&0xffffffe0==0xd50b7520:return 'IC_IVAU'
    if w==0xd5033fdf:return 'ISB'
    return None

def decode_for_cfg(word,pc):
    ins=decode(word,pc)
    if ins.flow!='unsupported':return ins
    name=known_fallthrough(word)
    if name is None:return ins
    return Instruction('UNSUPPORTED',{'word':word,'encoding_class':name},'next')
