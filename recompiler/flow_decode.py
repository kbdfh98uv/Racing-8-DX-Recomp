# SPDX-License-Identifier: GPL-3.0-or-later
"""Control-flow classification for valid A64 forms not yet lowered to C.

Do not mark an encoding as semantically implemented. This allows static
reachability to continue across known non-control instructions while the
native emitter still fails closed. No runtime decoding or execution.
"""
from aarch64 import Instruction, decode

_FP_BIN={0x1e204800:'FMAX',0x1e205800:'FMIN',0x1e206800:'FMAXNM',
         0x1e207800:'FMINNM',0x1e208800:'FNMUL'}

# Restricted forms verified independently with an AArch64 assembler/disassembler.
# Unspecified arrangements and reserved encodings still stop discovery.
_MORE_FIXED={
    0x4ea00800:'REV64_4S',0x6e200800:'REV32_16B',
    0x4ea0d800:'FCMEQ_ZERO_4S',0x4ea09800:'CMEQ_ZERO_4S',
    0x6ee0f800:'FNEG_2D',0x4e61d800:'SCVTF_2D',
    0x0c9f8800:'ST2_2S_POST',0x0c008800:'ST2_2S',
    0x4c408c00:'LD2_2D',0x4c408000:'LD2_16B',
    0x4e284800:'AESE',0x4e285800:'AESD',0x4e286800:'AESMC',0x4e287800:'AESIMC',
    0x6ea0c800:'FCMGE_ZERO_4S',0x7e30d800:'FADDP_SCALAR_S',
    0x6ea1d800:'FRSQRTE_4S',0x4ea1d800:'FRECPE_4S',0x4ea0f800:'FABS_4S',
    0x5e280800:'SHA1H',0x5e282800:'SHA256SU0',
    0x0c000800:'ST4_2S',0x4c008000:'ST2_16B',
    0x0e21d800:'SCVTF_2S',0x5e281800:'SHA1SU1',0x0c408800:'LD2_2S',
    0x6ea0f800:'FNEG_4S',0x4e21d800:'SCVTF_4S',0x4ea0e800:'FCMLT_ZERO_4S',
    0x0ea1b800:'FCVTZS_2S',0x2ea1b800:'FCVTZU_2S',
    0x4ea1b800:'FCVTZS_4S',0x6ea1b800:'FCVTZU_4S',
    0x4ee1b800:'FCVTZS_2D',0x6ee1b800:'FCVTZU_2D',
    0x6e208800:'CMGE_ZERO_16B',
}
_MORE_THREE_REG={0x2e20d400:'FADDP_2S',0x6e601c00:'BSL_16B',0x0ee0e000:'PMULL_1D',
                 0x1ac04000:'CRC32B',0x1ac04400:'CRC32H',0x1ac04800:'CRC32W',
                 0x9ac04c00:'CRC32X',0x1ac05000:'CRC32CB',0x1ac05400:'CRC32CH',
                 0x1ac05800:'CRC32CW',0x9ac05c00:'CRC32CX',
                 0x6ea0e400:'FCMGT_4S',0x6e20e400:'FCMGE_4S',
                 0x5e003000:'SHA1SU0',0x4ee0e000:'PMULL2_2D',0x6ea01c00:'BIT_16B',
                 0x4e20fc00:'FRECPS_4S',0x4ea0fc00:'FRSQRTS_4S',
                 0x5e000000:'SHA1C',0x5e004000:'SHA256H',
                 0x5e001000:'SHA1P',0x5e005000:'SHA256H2',0x2ea0e400:'FCMGT_2S',
                 0x5e002000:'SHA1M',0x5e006000:'SHA256SU1',0x2e601c00:'BSL_8B'}
_MORE_IMM={0x4f000400:'MOVI_4S',0x4f006400:'MOVI_4S_LSL24',
           0x4f008400:'MOVI_8H',0x4f00f400:'FMOV_4S_IMM',0x0f00f400:'FMOV_2S_IMM',
           0x0f006400:'MOVI_2S_LSL24',0x4f002400:'MOVI_4S_LSL8'}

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
    # Additional observed ordinary fallthrough classes, not native lowering.
    key=w&0xfffffc00
    if key in _MORE_FIXED:return _MORE_FIXED[key]
    key=w&0xffe0fc00
    if key in _MORE_THREE_REG:return _MORE_THREE_REG[key]
    key=w&0xfff8fc00
    if key in _MORE_IMM:return _MORE_IMM[key]
    if w&0xffe0fc00==0x5e000400:
        imm5=(w>>16)&31
        if imm5 and (imm5&-imm5)<=8:return 'DUP_SCALAR_ELEMENT'
    if w&0xffc0f400==0x5f809000:return 'FMUL_SCALAR_ELEMENT_S'
    if w&0xffc0f400==0x0f802000:return 'SMLAL_ELEMENT_S'
    if w&0xffc0f400==0x4f808000:return 'MUL_ELEMENT_S'
    if w&0xff80fc00 in (0x0f008400,0x0f009c00) and 1<=((w>>19)&15)<=7:
        return 'SHRN' if w&0xfc00==0x8400 else 'SQRSHRN'
    if w&0xffc00000==0xf9800000 and w&31 in (3,19):return 'PRFM_UNSIGNED'
    if w&0xffffffe0 in (0xd50b7e20,0xd50b7b20):return 'DC_CACHE_MAINTENANCE'
    if w==0xd5033b9f:return 'DSB_ISH'
    if w&0xffffffe0==0xd50b7520:return 'IC_IVAU'
    if w==0xd5033fdf:return 'ISB'
    if w==0xd503203f:return 'YIELD'
    return None

def decode_for_cfg(word,pc):
    ins=decode(word,pc)
    if ins.flow!='unsupported':return ins
    name=known_fallthrough(word)
    if name is None:return ins
    return Instruction('UNSUPPORTED',{'word':word,'encoding_class':name},'next')
