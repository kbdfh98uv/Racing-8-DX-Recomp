# SPDX-License-Identifier: GPL-3.0-or-later
"""Classify valid A64 forms and explicit guest-profile lowerings for discovery.

Retain fallthrough for recognized but unlowered encodings. Only enable
guest-specific lowering under the matching explicit model. No runtime
decoding or execution.
"""
from aarch64 import Instruction, decode
from phase9_evidence import exception_encoding

HOSTED_SYSTEM_OPS={'DSB_SY':1,'DSB_ISH':2,'ISB':3,'DC_CIVAC':4,'DC_CVAU':5,'IC_IVAU':6}

# Cortex-A57 MPCore TRM, DDI 0488F, section 4.3.26. This is an explicit
# guest model, never inferred from the host CPU or a generic AArch64 image.
GUEST_CTR_EL0={'cortex-a57':0x8444c004}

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
    if w==0xd5033f9f:return 'DSB_SY'
    if w&0xffc003e0==0xf98003e0 and w&31 in (0,3,16,19):return 'PRFM_UNSIGNED'
    if w&0xffffffe0==0xd50b7e20:return 'DC_CIVAC'
    if w&0xffffffe0==0xd50b7b20:return 'DC_CVAU'
    if w==0xd5033b9f:return 'DSB_ISH'
    if w&0xffffffe0==0xd50b7520:return 'IC_IVAU'
    if w==0xd5033fdf:return 'ISB'
    return None

def decode_for_cfg(word,pc,*,guest_cpu=None,hosted_system=False):
    ins=decode(word,pc)
    if ins.flow!='unsupported':return ins
    name=known_fallthrough(word)
    if hosted_system and guest_cpu=='cortex-a57':
        if name in HOSTED_SYSTEM_OPS:
            return Instruction(name,{'rt':word&31} if HOSTED_SYSTEM_OPS[name]>=4 else {})
        if exception_encoding(word,guest_cpu):
            return Instruction('HOSTED_UNDEFINED',{},'fault')
    if name is None:return ins
    if name=='MRS_CTR_EL0' and guest_cpu in GUEST_CTR_EL0:
        return Instruction(name,{'rt':word&31},'next')
    return Instruction('UNSUPPORTED',{'word':word,'encoding_class':name},'next')
