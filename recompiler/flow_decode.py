# SPDX-License-Identifier: GPL-3.0-or-later
"""Control-flow classification for valid A64 forms not yet lowered to C.

Do not mark an encoding as semantically implemented. This allows static
reachability to continue across known non-control instructions while the
native emitter still fails closed. No runtime decoding or execution.
"""
from aarch64 import Instruction, decode

_FP_BIN={0x1e204800:'FMAX',0x1e205800:'FMIN',0x1e206800:'FMAXNM',
         0x1e207800:'FMINNM',0x1e208800:'FNMUL'}

def known_fallthrough(w):
    key=w&0xffbffc00
    if key in (0x5e21d800,0x7e21d800):
        return 'SIMD_UCVTF' if w&(1<<29) else 'SIMD_SCVTF'
    if w&0xfffffc00 in (0x1e22c000,0x1e624000):return 'FCVT_SD'
    key=w&0xffa0fc00
    if key in _FP_BIN:return _FP_BIN[key]
    if w&0xffa00c00==0x1e200400:return 'FCCMPE' if w&16 else 'FCCMP'
    if w&0xfff8fc00 in (0x2f00e400,0x6f00e400):return 'MOVI_BYTE_MASK'
    if w&0xffe08400==0x6e000400:
        imm5=(w>>16)&31; imm4=(w>>11)&15
        if imm5:
            size=(imm5&-imm5).bit_length()-1
            if size<=3 and not imm4&((1<<size)-1):return 'INS_ELEMENT'
    if w&0xbfc0f400==0x0f809000:return 'FMUL_ELEMENT_S'
    if w&0x9f80fc00==0x0f00a400 and 1<=((w>>19)&15)<=7:
        return 'USHLL' if w&(1<<29) else 'SSHLL'
    key=w&0x7fbf0000
    if key in (0x1e180000,0x1e190000) and (w&(1<<31) or (w>>10)&63>=32):
        return 'FCVTZU_FIXED' if key==0x1e190000 else 'FCVTZS_FIXED'
    if w&0xffffffe0 in (0xd53b0020,0xd53be020):return 'MRS_COUNTER_OR_CTR'
    if w==0xd5033f9f:return 'DSB_SY'
    if w&0xffc00000==0xf9800000 and w&31 in (0,16):return 'PRFM_UNSIGNED'
    return None

def decode_for_cfg(word,pc):
    ins=decode(word,pc)
    if ins.flow!='unsupported':return ins
    name=known_fallthrough(word)
    if name is None:return ins
    return Instruction('UNSUPPORTED',{'word':word,'encoding_class':name},'next')
