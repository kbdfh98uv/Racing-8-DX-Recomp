# SPDX-License-Identifier: GPL-3.0-or-later
"""First-party AArch64 instruction decoder; never executes instructions."""
from dataclasses import dataclass, field

MASK=(1<<64)-1

def signed(n,bits):
    return (n ^ (1<<(bits-1))) - (1<<(bits-1))

@dataclass(frozen=True)
class Instruction:
    op: str
    operands: dict = field(default_factory=dict)
    flow: str = 'next'
    target: int | None = None

def bitmask(n, immr, imms, width, immediate):
    # ARM DecodeBitMasks: derive element width, rotate and replicate.
    length=((n<<6)|((~imms)&63)).bit_length()-1
    if length<1 or (1<<length)>width:return None
    levels=(1<<length)-1
    s=imms&levels; r=immr&levels; size=1<<length
    if immediate and s==levels:return None
    mask=(1<<size)-1
    def replicate(x):return sum(x<<i for i in range(0,width,size))
    ones=(1<<(s+1))-1
    wmask=replicate(((ones>>r)|(ones<<(size-r)))&mask)
    tmask=replicate((1<<(((s-r)&levels)+1))-1)
    return wmask,tmask

def fp_expand_imm(imm,fp_width):
    """Expand Arm VFPExpandImm exactly at translation time."""
    exp_bits=11 if fp_width==64 else 8
    frac_bits=fp_width-exp_bits-1
    b6=(imm>>6)&1
    exponent=((1-b6)<<(exp_bits-1))|(((1<<(exp_bits-3))-1 if b6 else 0)<<2)|((imm>>4)&3)
    return ((imm>>7)<<(fp_width-1))|(exponent<<frac_bits)|((imm&15)<<(frac_bits-4))

_VCOMPARE_ZERO={0x0e209800:'CMEQ',0x0e208800:'CMGT',0x2e208800:'CMGE',
                0x0e20a800:'CMLT',0x2e209800:'CMLE'}
_VREV_GROUP={0x0e201800:2,0x2e200800:4,0x0e200800:8}

def decode(w, pc):
    if not 0<=w<=0xffffffff or pc%4 or not 0<=pc<=MASK:
        raise ValueError('invalid instruction address or word')
    rd=w&31; rn=(w>>5)&31; sf=(w>>31)&1; width=32<<sf
    def target(imm): return (pc+imm)&MASK
    if w&0x7c000000==0x14000000:
        link=bool(w>>31)
        return Instruction('BL' if link else 'B',{},'call' if link else 'branch',target(signed(w&0x3ffffff,26)*4))
    if w&0xff000010==0x54000000:
        return Instruction('B.cond',{'cond':w&15},'conditional',target(signed((w>>5)&0x7ffff,19)*4))
    if w&0x7e000000==0x34000000:
        return Instruction('CBNZ' if w&(1<<24) else 'CBZ',{'rt':rd,'width':width},'conditional',target(signed((w>>5)&0x7ffff,19)*4))
    if w&0x7e000000==0x36000000:
        bit=((w>>31)&1)*32+((w>>19)&31)
        return Instruction('TBNZ' if w&(1<<24) else 'TBZ',{'rt':rd,'bit':bit},'conditional',target(signed((w>>5)&0x3fff,14)*4))
    for enc,op,flow in ((0xd61f0000,'BR','indirect'),(0xd63f0000,'BLR','indirect_call'),(0xd65f0000,'RET','return')):
        if w&0xfffffc1f==enc:return Instruction(op,{'rn':rn},flow)
    if w&0x1f800000==0x12800000:
        opc=(w>>29)&3; shift=((w>>21)&3)*16
        if opc!=1 and shift<width:
            return Instruction({0:'MOVN',2:'MOVZ',3:'MOVK'}[opc],{'rd':rd,'imm':(w>>5)&0xffff,'shift':shift,'width':width})
    if w&0x1f800000==0x11000000:
        op='SUB' if w&(1<<30) else 'ADD'
        flags=bool(w&(1<<29))
        return Instruction(op+('S' if flags else ''),{'rd':rd,'rn':rn,'imm':((w>>10)&0xfff)<<(12 if w&(1<<22) else 0),'width':width,'set_flags':flags})
    # Add/subtract shifted register: no SP, R31 denotes ZR.
    if w&0x1f200000==0x0b000000:
        shift=(w>>22)&3; amount=(w>>10)&63
        if shift!=3 and amount<width:
            op='SUB' if w&(1<<30) else 'ADD'
            flags=bool(w&(1<<29))
            return Instruction(op+('S' if flags else '')+'_REG',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'shift':shift,'amount':amount,'width':width,'set_flags':flags})
    if w&0x1f000000==0x0a000000:
        opc=(w>>29)&3; amount=(w>>10)&63
        if amount<width:
            op=('AND','ORR','EOR','ANDS')[opc]
            return Instruction(op+'_REG',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'shift':(w>>22)&3,'amount':amount,'width':width,'invert':bool(w&(1<<21)),'set_flags':opc==3})
    # Multiply-add/subtract, including the MUL and MNEG aliases.
    if w&0x7fe00000==0x1b000000:
        return Instruction('MSUB' if w&(1<<15) else 'MADD',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'ra':(w>>10)&31,'width':width})
    # Widening 32x32 multiply and high half of 64x64 multiply.
    key=w&0xffe00000
    if key in (0x9b200000,0x9ba00000):
        op=('U' if key==0x9ba00000 else 'S')+('MSUBL' if w&(1<<15) else 'MADDL')
        return Instruction(op,{'rd':rd,'rn':rn,'rm':(w>>16)&31,'ra':(w>>10)&31})
    key=w&0xffe0fc00
    if key in (0x9b407c00,0x9bc07c00):
        return Instruction('SMULH' if key==0x9b407c00 else 'UMULH',
                           {'rd':rd,'rn':rn,'rm':(w>>16)&31})
    # Logical immediate: bitmask is decoded at export, not at runtime.
    if w&0x1f800000==0x12000000:
        n=(w>>22)&1; immr=(w>>16)&63; imms=(w>>10)&63
        masks=bitmask(n,immr,imms,width,True) if sf or not n else None
        if masks is not None:
            opc=(w>>29)&3
            return Instruction(('AND','ORR','EOR','ANDS')[opc]+'_IMM',{'rd':rd,'rn':rn,'imm':masks[0],'width':width,'set_flags':opc==3})
    if w&0x1f800000==0x13000000:
        n=(w>>22)&1; immr=(w>>16)&63; imms=(w>>10)&63; opc=(w>>29)&3
        if n==sf and immr<width and imms<width and opc!=3:
            masks=bitmask(n,immr,imms,width,False)
            if masks is not None:
                return Instruction(('SBFM','BFM','UBFM')[opc],{'rd':rd,'rn':rn,'r':immr,'s':imms,'wmask':masks[0],'tmask':masks[1],'width':width})
    # Conditional compare register/immediate: R31 is ZR, no GPR write.
    if w&0x3fe00410==0x3a400000:
        o={'rn':rn,'width':width,'cond':(w>>12)&15,'nzcv':w&15}
        o['imm' if w&(1<<11) else 'rm']=(w>>16)&31
        return Instruction('CCMP' if w&(1<<30) else 'CCMN',o)
    # CSEL/CSINC/CSINV/CSNEG, including CSET, CINC and CNEG aliases.
    if w&0x3fe00800==0x1a800000:
        return Instruction(('CSEL','CSINC','CSINV','CSNEG')[((w>>30)&1)*2+((w>>10)&1)],
                           {'rd':rd,'rn':rn,'rm':(w>>16)&31,'cond':(w>>12)&15,'width':width})
    if w&0x7fe0fc00 in (0x1ac00800,0x1ac00c00):
        return Instruction('SDIV' if w&(1<<10) else 'UDIV',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'width':width})
    if w&0x7fe0fc00 in (0x1ac02000,0x1ac02400,0x1ac02800,0x1ac02c00):
        return Instruction('SHIFT_VAR',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'kind':(w>>10)&3,'width':width})
    # Integer pairs, including non-temporal hints and LDPSW.
    if w&0x3e000000==0x28000000:
        opc=(w>>30)&3; mode=(w>>23)&3; load=bool(w&(1<<22))
        if opc in (0,2) or (opc==1 and load and mode!=0):
            size=8 if opc==2 else 4
            rt2=(w>>10)&31
            if not (load and rd==rt2) and not (mode in (1,3) and rn!=31 and rn in (rd,rt2)):
                operands={'rt':rd,'rt2':rt2,'rn':rn,'bytes':size,
                          'offset':signed((w>>15)&127,7)*size,'mode':mode}
                if opc==1:operands.update(signed=True,width=64)
                return Instruction('LDP' if load else 'STP',operands)
    # SIMD/FP pairs (S/D/Q), including LDNP/STNP. SIMD and GPR indices
    # name different register banks; only overlapping load destinations
    # are constrained-unpredictable.
    if w&0x3e000000==0x2c000000:
        opc=(w>>30)&3;mode=(w>>23)&3;load=bool(w&(1<<22));rt2=(w>>10)&31
        if opc<3 and not (load and rd==rt2):
            size=4<<opc
            return Instruction('VLDP' if load else 'VSTP',{'rt':rd,'rt2':rt2,'rn':rn,'bytes':size,
                'offset':signed((w>>15)&127,7)*size,'mode':mode})
    # Integer signed-offset unscaled / pre-index / post-index forms.
    # FEAT_LSE single-register atomics. CASP and LDAPR are separate classes.
    # Decode before generic load/store forms; no guessed reserved opcodes.
    if w&0x3f200c00==0x38200000:
        kind=(w>>12)&15
        if kind<=8:
            return Instruction('LSE_RMW',{'rt':rd,'rn':rn,'rs':(w>>16)&31,
                'bytes':1<<((w>>30)&3),'kind':kind,
                'acquire':bool(w&(1<<23)) and rd!=31,'release':bool(w&(1<<22))})
    if w&0x3fa07c00==0x08a07c00:
        return Instruction('LSE_CAS',{'rt':rd,'rn':rn,'rs':(w>>16)&31,
            'bytes':1<<((w>>30)&3),'kind':9,
            'acquire':bool(w&(1<<22)),'release':bool(w&(1<<15))})
    if w&0x3f200000==0x38000000:
        opc=(w>>22)&3; mode=(w>>10)&3; size=1<<((w>>30)&3)
        if (opc<2 or size<4 or (size==4 and opc==2)) and mode!=2 and not (mode and rn!=31 and rn==rd):
            return Instruction('LDR' if opc else 'STR',{'rt':rd,'rn':rn,'bytes':size,'offset':signed((w>>12)&511,9),'mode':mode,'signed':opc>=2,'width':64 if size==8 or opc==2 else 32})
    # System registers in the existing guest-context ABI.
    sysregs={0xd53bd040:'tpidr_el0',0xd53bd060:'tpidrro_el0',
             0xd53b4400:'fpcr',0xd53b4420:'fpsr',0xd53b4200:'nzcv'}
    sys=w&0xffffffe0
    if sys==0xd53be020:return Instruction('MRS_CNTPCT',{'rt':rd})
    if sys in sysregs:return Instruction('MRS',{'rt':rd,'register':sysregs[sys]})
    if sys|0x00200000 in sysregs and sys&0xffe00000==0xd5000000 and sys!=0xd51bd060:
        return Instruction('MSR',{'rt':rd,'register':sysregs[sys|0x00200000]})
    # EXTR and add/subtract with extended operand.
    if w&0x1fa00000==0x0b200000:
        option=(w>>13)&7; amount=(w>>10)&7
        if amount<=4:
            op='SUB' if w&(1<<30) else 'ADD'; flags=bool(w&(1<<29))
            return Instruction(op+'_EXT',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'option':option,'amount':amount,'width':width,'set_flags':flags})
    if w&0x1fe0fc00==0x1a000000:
        return Instruction('SBC' if w&(1<<30) else 'ADC',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'width':width,'set_flags':bool(w&(1<<29))})
    if w&0x7fa00000==0x13800000 and ((w>>22)&1)==sf:
        amount=(w>>10)&63
        if amount<width:return Instruction('EXTR',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'amount':amount,'width':width})
    unary={0x5ac00000:'RBIT',0x5ac00400:'REV16',0x5ac00800:'REV32',0x5ac00c00:'REV64',0x5ac01000:'CLZ',0x5ac01400:'CLS'}
    key=w&0x7ffffc00
    if key in unary and (sf or key!=0x5ac00c00):
        return Instruction(unary[key],{'rd':rd,'rn':rn,'width':width})
    # Non-SP PRFM unsigned immediate: only the observed named guest hints.
    if w&0xffc00000==0xf9800000 and rd in (0,3,16,19) and rn!=31:
        return Instruction('PRFM',{'rn':rn,'offset':((w>>10)&0xfff)*8,'hint':rd})
    # Integer literal loads, excluding SIMD and prefetch.
    if w&0x3f000000==0x18000000:
        opc=(w>>30)&3
        if opc!=3:return Instruction('LDR_LITERAL',{'rt':rd,'address':target(signed((w>>5)&0x7ffff,19)*4),'bytes':8 if opc==1 else 4,'width':32 if opc==0 else 64,'signed':opc==2})
    if w&0x3f200c00==0x38200800:
        opc=(w>>22)&3;size=1<<((w>>30)&3);option=(w>>13)&7
        if option in (2,3,6,7) and (opc<2 or size<4 or (size==4 and opc==2)):
            return Instruction('STR' if opc==0 else 'LDR',{'rt':rd,'rn':rn,'bytes':size,'offset':0,'rm':(w>>16)&31,'option':option,
                  'amount':((w>>30)&3) if w&(1<<12) else 0,'signed':opc>=2,'width':64 if size==8 or opc==2 else 32})
    if w&0x1f000000==0x10000000:
        imm=signed(((w>>5)&0x7ffff)*4+((w>>29)&3),21)
        page=bool(w>>31)
        return Instruction('ADRP' if page else 'ADR',{'rd':rd,'address':(((pc&~4095)+(imm<<12)) if page else pc+imm)&MASK})
    if w&0x3f000000==0x39000000:
        opc=(w>>22)&3; size=1<<((w>>30)&3)
        if opc<2 or size<4 or (size==4 and opc==2):
            return Instruction('LDR' if opc else 'STR',{'rt':rd,'rn':rn,'bytes':size,'offset':((w>>10)&0xfff)*size,'signed':opc>=2,'width':64 if size==8 or opc==2 else 32})
    # Armv8 Advanced SIMD AES transforms, one full 128-bit state.
    key=w&0xfffffc00
    if key in (0x4e284800,0x4e285800,0x4e286800,0x4e287800):
        return Instruction('VAES',{'rd':rd,'rn':rn,'kind':((w>>12)&7)-4})
    # Armv8 SHA-256: fixed 4S, with an implicit first input in Vd.
    if key==0x5e282800:
        return Instruction('VSHA256',{'rd':rd,'rn':rn,'rm':0,'kind':2})
    # SHA1H/SU1 are the two fixed-register-width forms.
    if key in (0x5e280800,0x5e281800):
        return Instruction('VSHA1',{'rd':rd,'rn':rn,'rm':0,'kind':4+((key>>12)&1)})
    if w&0xffe0fc00 in (0x5e000000,0x5e001000,0x5e002000,0x5e003000):
        return Instruction('VSHA1',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'kind':(w>>12)&3})
    key=w&0xffe0fc00
    if key in (0x5e004000,0x5e005000,0x5e006000):
        kind=3 if key==0x5e006000 else (key>>12)&1
        return Instruction('VSHA256',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'kind':kind})
    # 64x64 carryless polynomial multiply from the selected D lanes.
    if key in (0x0ee0e000,0x4ee0e000):
        return Instruction('VPMULL',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'lane':(w>>30)&1})
    # CRC source widths 8/16/32 require sf=0; 64 requires sf=1.
    if key in (0x1ac04000,0x1ac04400,0x1ac04800,0x9ac04c00,
               0x1ac05000,0x1ac05400,0x1ac05800,0x9ac05c00):
        return Instruction('CRC32',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                          'bytes':1<<((w>>10)&3),'castagnoli':bool(w&(1<<12))})
    # Float-to-integer vector conversions, explicitly round toward zero.
    key=w&0x9fbffc00
    if key==0x0ea1b800 and (not w&(1<<22) or w&(1<<30)):
        return Instruction('VFP_TO_INT_Z',{'rd':rd,'rn':rn,'width':64 if w&(1<<22) else 32,
                         'bytes':16 if w&(1<<30) else 8,'signed':not bool(w&(1<<29))})
    # NEON FP32/FP64 arithmetic (vector encodings independently assembled).
    key=w&0xbfa0fc00
    vector_fp={0x0e20d400:'FADD',0x0ea0d400:'FSUB',0x2e20dc00:'FMUL',0x2e20fc00:'FDIV'}
    if key in vector_fp:
        width=64 if w&(1<<22) else 32; total=16 if w&(1<<30) else 8
        if width==32 or total==16:
            return Instruction('VFP_BINARY',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'width':width,'bytes':total,'kind':vector_fp[key]})
    if w&0xbfbffc00==0x2ea1f800:
        width=64 if w&(1<<22) else 32; total=16 if w&(1<<30) else 8
        if width==32 or total==16:
            return Instruction('VFP_SQRT',{'rd':rd,'rn':rn,'width':width,'bytes':total})
    # Observed FP32 SIMD comparisons. The zero forms have no Vm field.
    key=w&0xfffffc00
    if key in (0x4ea0d800,0x6ea0c800,0x4ea0e800):
        cmp=0 if key==0x4ea0d800 else 2 if key==0x6ea0c800 else 3
        return Instruction('VFP_COMPARE',{'rd':rd,'rn':rn,'rm':0,'bytes':16,'cmp':cmp,'zero':True})
    key=w&0xffe0fc00
    if key in (0x2ea0e400,0x6ea0e400,0x6e20e400):
        return Instruction('VFP_COMPARE',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
            'bytes':16 if w&(1<<30) else 8,'cmp':2 if key==0x6e20e400 else 1,'zero':False})
    # Observed reciprocal refinement instructions: fused FP32, four lanes.
    key=w&0xffe0fc00
    if key in (0x4e20fc00,0x4ea0fc00):
        return Instruction('VFP_RECIP_STEP',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
             'sqrt':key==0x4ea0fc00})
    # Observed FP32 reciprocal estimates, each with one vector input.
    key=w&0xfffffc00
    if key in (0x4ea1d800,0x6ea1d800):
        return Instruction('VFP_RECIP_EST',{'rd':rd,'rn':rn,'sqrt':key==0x6ea1d800})
    # Integer SCVTF (unscaled), signed 2S/4S/2D only.
    key=w&0xfffffc00
    if key in (0x0e21d800,0x4e21d800,0x4e61d800):
        return Instruction('VINT_TO_FP',{'rd':rd,'rn':rn,'width':64 if w&(1<<22) else 32,
             'bytes':16 if w&(1<<30) else 8})
    # FADDP vector 2S/4S/2D, or scalar from the two low S/D lanes.
    if w&0xbfa0fc00==0x2e20d400 or w&0xffbffc00==0x7e30d800:
        fw=64 if w&(1<<22) else 32;scalar=bool(w&(1<<28))
        total=fw//8 if scalar else 16 if w&(1<<30) else 8
        if scalar or fw==32 or total==16:
            return Instruction('VFP_PAIR_ADD',{'rd':rd,'rn':rn,'rm':0 if scalar else (w>>16)&31,
                'width':fw,'bytes':total,'scalar':scalar})
    key=w&0xbfbffc00
    if key in (0x0ea0f800,0x2ea0f800):
        fw=64 if w&(1<<22) else 32;total=16 if w&(1<<30) else 8
        if fw==32 or total==16:
            return Instruction('VFP_SIGN',{'rd':rd,'rn':rn,'width':fw,'bytes':total,
                'negate':key==0x2ea0f800})
    # Scalar/vector FMUL by element (S/D only, not FMULX or FP16).
    if w&0xbf80f400==0x0f809000 or w&0xff80f400==0x5f809000:
        width=64 if w&(1<<22) else 32;scalar=bool(w&(1<<28))
        total=width//8 if scalar else 16 if w&(1<<30) else 8
        if (width==32 or scalar or total==16) and (width==32 or not w&(1<<21)):
            h=(w>>11)&1;l=(w>>21)&1
            return Instruction('VFMUL_ELEMENT',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'width':width,
                'bytes':total,'index':2*h+l if width==32 else h})
    # Vector fused multiply-accumulate, including indexed elements.
    key=w&0xbfa0fc00
    if key in (0x0e20cc00,0x0ea0cc00):
        fw=64 if w&(1<<22) else 32;total=16 if w&(1<<30) else 8
        if fw==32 or total==16:
            return Instruction('VFP_FUSED',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'width':fw,'bytes':total,'index':-1,'subtract':bool(w&(1<<23))})
    key=w&0xbf80f400
    scalar_key=w&0xff80f400
    if key in (0x0f801000,0x0f805000) or scalar_key in (0x5f801000,0x5f805000):
        fw=64 if w&(1<<22) else 32
        scalar=bool(w&(1<<28))
        total=fw//8 if scalar else 16 if w&(1<<30) else 8
        if (fw==32 or scalar or total==16) and (fw==32 or not w&(1<<21)):
            index=((w>>11)&1)*(2 if fw==32 else 1)+((w>>21)&1)
            return Instruction('VFP_FUSED',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'width':fw,'bytes':total,'index':index,'subtract':bool(w&(1<<14))})
    # Scalar FP single/double fused multiply-add/subtract.
    if w&0xff800000==0x1f000000:
        return Instruction('FP_FUSED',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'ra':(w>>10)&31,
            'width':64 if w&(1<<22) else 32,'kind':((w>>20)&2)|((w>>15)&1)})
    # FMOV immediate, scalar S/D. Expand the exact architectural bit pattern
    # at translation time; no host floating-point conversion or rounding.
    if w&0xffa01fe0==0x1e201000:
        fp_width=64 if w&(1<<22) else 32
        imm=(w>>13)&255
        bits=fp_expand_imm(imm,fp_width)
        return Instruction('FMOV_IMM',{'rd':rd,'width':fp_width,'bits':bits})
    # Scalar FP single/double. Half precision remains unsupported.
    key=w&0xffa0fc00
    fpbin={0x1e202800:'FADD',0x1e203800:'FSUB',0x1e200800:'FMUL',0x1e201800:'FDIV',0x1e208800:'FNMUL'}
    if key in fpbin:
        return Instruction('FP_BINARY',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'width':64 if w&(1<<22) else 32,'kind':fpbin[key]})
    if key in (0x1e204800,0x1e205800,0x1e206800,0x1e207800):
        return Instruction('FP_MINMAX',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
            'width':64 if w&(1<<22) else 32,'minimum':bool(w&(1<<12)),
            'number':bool(w&(1<<13))})
    key=w&0xffbffc00
    fpun={0x1e21c000:'FSQRT',0x1e20c000:'FABS',0x1e214000:'FNEG'}
    if key in fpun:
        return Instruction('FP_UNARY',{'rd':rd,'rn':rn,'width':64 if w&(1<<22) else 32,'kind':fpun[key]})
    if w&0xffa0fc07==0x1e202000:
        zero=bool(w&8)
        if not zero or (w>>16)&31==0:
            return Instruction('FP_COMPARE',{'rn':rn,'rm':(w>>16)&31,'width':64 if w&(1<<22) else 32,'zero':zero,'signal':bool(w&16)})
    # Conditional FP compare uses the pre-instruction condition flags.
    if w&0xffa00c00==0x1e200400:
        return Instruction('FP_CCMP',{'rn':rn,'rm':(w>>16)&31,
            'width':64 if w&(1<<22) else 32,'cond':(w>>12)&15,'nzcv':w&15,
            'signal':bool(w&16)})
    if w&0xffa00c00==0x1e200c00:
        return Instruction('FP_SELECT',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'width':64 if w&(1<<22) else 32,'cond':(w>>12)&15})
    # Scalar conversion between binary32 and binary64, excluding FP16.
    key=w&0xfffffc00
    if key in (0x1e22c000,0x1e624000):
        return Instruction('FP_CVT_SD',{'rd':rd,'rn':rn,'widen':key==0x1e22c000})
    # FRINT scalar S/D, excluding FP16 and optional FRINT32/64 extensions.
    key=w&0xffbffc00
    rounds={0x1e244000:0,0x1e264000:1,0x1e24c000:2,0x1e254000:3,
            0x1e25c000:4,0x1e27c000:5,0x1e274000:6}
    if key in rounds:
        return Instruction('FP_ROUND',{'rd':rd,'rn':rn,'width':64 if w&(1<<22) else 32,
            'rounding':rounds[key]})
    # Advanced SIMD scalar, unscaled integer bits in the low S/D lane.
    key=w&0xffbffc00
    if key in (0x5e21d800,0x7e21d800):
        return Instruction('SIMD_INT_TO_FP',{'rd':rd,'rn':rn,
            'width':64 if w&(1<<22) else 32,'signed':key==0x5e21d800})
    # Unscaled scalar integer-to-FP conversion, W/X to S/D.
    key=w&0x7fbffc00
    if key in (0x1e220000,0x1e230000):
        return Instruction('INT_TO_FP',{'rd':rd,'rn':rn,'width':width,
            'fp_width':64 if w&(1<<22) else 32,'signed':key==0x1e220000})
    rounding={0x1e200000:0,0x1e210000:0,0x1e240000:1,0x1e250000:1,
              0x1e280000:2,0x1e290000:2,0x1e300000:3,0x1e310000:3}
    if key in rounding:
        return Instruction('FP_TO_INT_ROUND',{'rd':rd,'rn':rn,'width':width,
            'fp_width':64 if w&(1<<22) else 32,'signed':not bool(key&(1<<16)),
            'rounding':rounding[key]})
    if key in (0x1e380000,0x1e390000):
        return Instruction('FP_TO_INT',{'rd':rd,'rn':rn,'width':width,
            'fp_width':64 if w&(1<<22) else 32,'signed':key==0x1e380000})
    # Scalar floating-point to fixed-point W/X, rounding toward zero.
    key=w&0x7fbf0000
    fbits=64-((w>>10)&63)
    if key in (0x1e180000,0x1e190000) and fbits<=width:
        return Instruction('FP_TO_FIXED',{'rd':rd,'rn':rn,'width':width,
            'fp_width':64 if w&(1<<22) else 32,'signed':key==0x1e180000,'fbits':fbits})
    # FMOV bit transfers and scalar register copies, not FP arithmetic.
    key=w&0xfffffc00
    if key in (0x9e660000,0x1e260000,0x9e670000,0x1e270000,0x1e604000,0x1e204000):
        direction='to_gpr' if key in (0x9e660000,0x1e260000) else 'from_gpr' if key in (0x9e670000,0x1e270000) else 'scalar'
        return Instruction('FMOV_BITS',{'rd':rd,'rn':rn,'width':64 if key in (0x9e660000,0x9e670000,0x1e604000) else 32,'direction':direction})
    # Integer vector comparisons against zero (not the scalar/FP forms).
    key=w&0xbf3ffc00
    compare_zero=_VCOMPARE_ZERO.get(key)
    if compare_zero is not None:
        lane=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if lane!=8 or total==16:
            return Instruction('VCMP_ZERO',{'rd':rd,'rn':rn,'bytes':total,'lane':lane,'kind':compare_zero})
    # Reverse the order of lanes within 16/32/64-bit groups, not the
    # bytes within a lane. Equal or wider lanes are reserved encodings.
    key=w&0xbf3ffc00
    group=_VREV_GROUP.get(key)
    if group is not None:
        lane=1<<((w>>22)&3)
        if lane<group:
            return Instruction('VREV',{'rd':rd,'rn':rn,'bytes':16 if w&(1<<30) else 8,
                                       'group':group,'lane':lane})
    # SIMD logical and lane-wise integer operations. Q=0 clears high half.
    key=w&0xbfe0fc00
    logical={0x0e201c00:'AND',0x0ea01c00:'ORR',0x2e201c00:'EOR',0x0e601c00:'BIC',
             0x2e601c00:'BSL',0x2ea01c00:'BIT',0x2ee01c00:'BIF'}
    if key in logical:
        return Instruction('VLOGIC',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'bytes':16 if w&(1<<30) else 8,'kind':logical[key]})
    key=w&0xbf20fc00
    integer={0x0e208400:'ADD',0x2e208400:'SUB',0x0e209c00:'MUL'}
    if key in integer:
        size=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if not (size==8 and (total==8 or integer[key]=='MUL')):
            return Instruction('VINT',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'bytes':total,'lane':size,'kind':integer[key]})
    # 32-bit AdvSIMD by-element MUL and signed widening multiply-add.
    key=w&0xbfc0f400
    if key in (0x0f802000,0x0f808000):
        return Instruction('VMUL_ELEMENT_S',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
            'index':((w>>10)&2)|((w>>21)&1),'q':bool(w&(1<<30)),
            'accumulate':key==0x0f802000})
    # AdvSIMD immediate shifts; immh determines lane width, immb the count.
    key=w&0xbf80fc00
    shifts={0x0f005400:'SHL',0x0f000400:'SSHR',0x2f000400:'USHR',
            0x0f002400:'SRSHR',0x2f002400:'URSHR',0x0f001400:'SSRA',
            0x2f001400:'USRA',0x0f003400:'SRSRA',0x2f003400:'URSRA',
            0x2f005400:'SLI',0x2f004400:'SRI'}
    if key in shifts:
        imm=(w>>16)&127
        if imm>=8:
            bits=1<<(imm.bit_length()-1);total=16 if w&(1<<30) else 8
            if bits<64 or total==16:
                kind=shifts[key]
                amount=imm-bits if kind in ('SHL','SLI') else 2*bits-imm
                return Instruction('VSHIFT_IMM',{'rd':rd,'rn':rn,'lane':bits//8,
                    'bytes':total,'kind':kind,'amount':amount})
    # Integer multiply-accumulate and pairwise reductions.
    key=w&0xbf20fc00
    mac={0x0e209400:'MLA',0x2e209400:'MLS',0x0e208000:'SMLAL',
         0x2e208000:'UMLAL',0x0e20a000:'SMLSL',0x2e20a000:'UMLSL'}
    if key in mac:
        size=1<<((w>>22)&3);q=bool(w&(1<<30))
        if size<=4:
            kind=mac[key]
            return Instruction('VMAC',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'lane':size,'upper':q,'kind':kind})
    pair={0x0e20bc00:'ADDP',0x0e20a400:'SMAXP',0x0e20ac00:'SMINP',
          0x2e20a400:'UMAXP',0x2e20ac00:'UMINP'}
    if key in pair:
        size=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if size<=4 or (pair[key]=='ADDP' and total==16):
            return Instruction('VPAIR',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'lane':size,'bytes':total,'kind':pair[key]})
    key=w&0xbf3ffc00
    across={0x0e31b800:'ADDV',0x0e30a800:'SMAXV',0x0e31a800:'SMINV',
            0x2e30a800:'UMAXV',0x2e31a800:'UMINV',
            0x0e303800:'SADDLV',0x2e303800:'UADDLV'}
    if key in across:
        size=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if size<4 or (size==4 and total==16):
            return Instruction('VACROSS',{'rd':rd,'rn':rn,'lane':size,
                'bytes':total,'kind':across[key]})
    # Widening arithmetic and narrowing, with Q selecting the upper variant.
    key=w&0xbf20fc00
    widen={0x0e200000:'SADDL',0x2e200000:'UADDL',0x0e202000:'SSUBL',
           0x2e202000:'USUBL',0x0e20c000:'SMULL',0x2e20c000:'UMULL'}
    if key in widen:
        size=1<<((w>>22)&3)
        if size<=4:
            return Instruction('VWIDEN',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'lane':size,'upper':bool(w&(1<<30)),'kind':widen[key]})
    key=w&0xbf3ffc00
    narrow={0x0e212800:'XTN',0x0e214800:'SQXTN',0x2e214800:'UQXTN',0x2e212800:'SQXTUN'}
    if key in narrow:
        size=1<<((w>>22)&3)
        if size<=4:
            return Instruction('VNARROW',{'rd':rd,'rn':rn,'lane':size,
                'upper':bool(w&(1<<30)),'kind':narrow[key]})
    # Saturating add/subtract and variable shift, AdvSIMD vector forms.
    key=w&0xbf20fc00
    sat={0x0e200c00:'SQADD',0x2e200c00:'UQADD',0x0e202c00:'SQSUB',0x2e202c00:'UQSUB'}
    shift={0x0e204400:'SSHL',0x2e204400:'USHL'}
    if key in sat or key in shift:
        size=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if size!=8 or total==16:
            return Instruction('VSAT' if key in sat else 'VSHIFT',
                {'rd':rd,'rn':rn,'rm':(w>>16)&31,'bytes':total,'lane':size,
                 'kind':sat[key] if key in sat else shift[key]})
    # Non-saturating vector min/max (8/16/32-bit lanes).
    key=w&0xbf20fc00
    minmax={0x0e206400:'SMAX',0x0e206c00:'SMIN',0x2e206400:'UMAX',0x2e206c00:'UMIN'}
    if key in minmax:
        size=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if size<=4:
            return Instruction('VMINMAX',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'bytes':total,'lane':size,'kind':minmax[key]})
    # Integer unary operations, no saturating/QC variants.
    key=w&0xbf3ffc00
    unary={0x0e20b800:'ABS',0x2e20b800:'NEG',0x0e205800:'CNT',
           0x2e205800:'NOT',0x2e204800:'CLZ',0x0e204800:'CLS'}
    if key in unary:
        kind=unary[key];size=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if ((kind in ('ABS','NEG') and (size<8 or total==16)) or
            (kind in ('CNT','NOT') and size==1) or
            (kind in ('CLZ','CLS') and size<=4)):
            return Instruction('VUNARY',{'rd':rd,'rn':rn,'bytes':total,'lane':size,'kind':kind})
    # Integer vector comparisons, producing all-ones or zero per lane.
    key=w&0xbf20fc00
    compare={0x2e208c00:'CMEQ',0x0e203400:'CMGT',0x0e203c00:'CMGE',
             0x2e203400:'CMHI',0x2e203c00:'CMHS',0x0e208c00:'CMTST'}
    if key in compare:
        size=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if size!=8 or total==16:
            return Instruction('VCMP',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'bytes':total,'lane':size,'kind':compare[key]})
    # AdvSIMD MOVI/MVNI and FP32 FMOV. Expand immediate bits at translation time.
    if w&0x9ff80c00==0x0f000400:
        q=(w>>30)&1;op=(w>>29)&1;cmode=(w>>12)&15
        imm8=((w>>11)&0xe0)|((w>>5)&0x1f)
        value=None
        if cmode<12 and not (cmode&1):
            size=4 if cmode<8 else 2
            lane=imm8<<((cmode&6)*4)
            value=lane*(MASK//((1<<(size*8))-1))
        elif cmode in (12,13):
            shift=8*(cmode-11)
            lane=(imm8<<shift)|((1<<shift)-1)
            value=lane*0x100000001
        elif cmode==14:
            value=(sum(0xff<<(i*8) for i in range(8) if imm8&(1<<i))
                   if op else imm8*0x0101010101010101)
        elif cmode==15 and not op:
            value=fp_expand_imm(imm8,32)*0x100000001
        if value is not None:
            if op and cmode<14:value^=MASK
            return Instruction('VMOV_IMM',{'rd':rd,'low':value,'high':value if q else 0})
    # Immediate shifts that widen or narrow vector lanes.
    # immh=0 belongs to modified immediates; immh<3>=1 is reserved.
    key=w&0xbf80fc00
    if key in (0x0f008400,0x0f009c00,0x0f00a400,0x2f00a400):
        imm=(w>>16)&127
        if 8<=imm<64:
            bits=1<<(imm.bit_length()-1)
            args={'rd':rd,'rn':rn,'lane':bits//8,'upper':bool(w&(1<<30))}
            if key in (0x0f008400,0x0f009c00):
                return Instruction('VSHRN' if key==0x0f008400 else 'VSQRSHRN',
                                   dict(args,shift=2*bits-imm))
            return Instruction('VSHLL',dict(args,shift=imm-bits,signed=key==0x0f00a400))
    # AdvSIMD byte table lookup/extension (1–4 consecutive V registers).
    if w&0xbfe08c00==0x0e000000:
        return Instruction('VTABLE',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
            'bytes':16 if w&(1<<30) else 8,'count':1+((w>>13)&3),
            'extend':bool(w&(1<<12))})
    # Vector byte extraction and interleaving/deinterleaving permutations.
    if w&0xbfe08400==0x2e000000:
        total=16 if w&(1<<30) else 8; offset=(w>>11)&15
        if offset<total:
            return Instruction('VEXT',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'bytes':total,'offset':offset})
    key=w&0xbf20fc00
    permute={0x0e003800:'ZIP1',0x0e007800:'ZIP2',0x0e001800:'UZP1',
             0x0e005800:'UZP2',0x0e002800:'TRN1',0x0e006800:'TRN2'}
    if key in permute:
        size=1<<((w>>22)&3);total=16 if w&(1<<30) else 8
        if size!=8 or total==16:
            return Instruction('VPERM',{'rd':rd,'rn':rn,'rm':(w>>16)&31,
                'bytes':total,'lane':size,'kind':permute[key]})
    # Scalar DUP and vector-to-vector lane insertion both address the
    # full source register. An imm5 with no size bit is unallocated.
    insert_element=w&0xffe08400==0x6e000400
    if insert_element or w&0xffe0fc00==0x5e000400:
        imm5=(w>>16)&31
        if imm5&15:
            size=imm5&-imm5;index=imm5//(2*size)
            args={'rd':rd,'rn':rn,'lane':size,'index':index}
            if insert_element:
                # The source index's low size bits are ignored.
                args['source_index']=((w>>11)&15)//size
                return Instruction('VINS_LANE',args)
            return Instruction('VDUP_SCALAR',args)
    # AdvSIMD copy: general-register and vector-element forms.
    key=w&0xbfe0fc00
    if key in (0x0e000400,0x0e000c00,0x0e002c00,0x0e003c00,0x0e001c00):
        imm=(w>>16)&31;q=bool(w&(1<<30))
        if imm:
            size=imm&-imm;lane=imm//(2*size)
            if size in (1,2,4,8) and lane<16//size:
                if key==0x0e000400 and (q or size<8):
                    return Instruction('VDUP_LANE',{'rd':rd,'rn':rn,'bytes':16 if q else 8,'lane':size,'index':lane})
                if key==0x0e002c00 and (size<=2 or (q and size==4)):
                    return Instruction('VSMOV',{'rd':rd,'rn':rn,'lane':size,'index':lane,'width':64 if q else 32})
                if key==0x0e000c00 and lane==0 and (q or size<8):
                    return Instruction('VDUP',{'rd':rd,'rn':rn,'bytes':16 if q else 8,'lane':size})
                if key==0x0e003c00 and ((q and size==8) or (not q and size<=4)):
                    return Instruction('VUMOV',{'rd':rd,'rn':rn,'lane':size,'index':lane})
                if key==0x0e001c00 and q:
                    return Instruction('VINS',{'rd':rd,'rn':rn,'lane':size,'index':lane})
    # LD1/ST1 lane/list, LD1R and interleaved structures.
    # The post-index register field is reserved zero without writeback.
    key=w&0xbf200000
    if key in (0x0c000000,0x0d000000):
        post=bool(w&(1<<23));rm=(w>>16)&31;load=bool(w&(1<<22))
        q=(w>>30)&1;sz=(w>>10)&3;s=(w>>12)&1
        if post or rm==0:
            args={'rt':rd,'rn':rn,'post':post,'rm':rm,'load':load}
            if key==0x0c000000:
                count={7:1,10:2,6:3,2:4}.get((w>>12)&15)
                if count:
                    return Instruction('VSTRUCT',dict(args,kind='list',bytes=8<<q,count=count))
                opcode=(w>>12)&15
                if (q or sz<3) and opcode==8 and not load:
                    return Instruction('VSTRUCT',dict(args,kind='st2',bytes=8<<q,count=2,lane=1<<sz))
                # Leave the new SP forms for the guest's alignment policy.
                if (q or sz<3) and rn!=31:
                    if opcode==8 and load:
                        return Instruction('VSTRUCT',dict(args,kind='ld2',bytes=8<<q,count=2,lane=1<<sz))
                    if opcode==0 and not load:
                        return Instruction('VSTRUCT',dict(args,kind='st4',bytes=8<<q,count=4,lane=1<<sz))
            else:
                opcode=(w>>13)&7
                if opcode==0:
                    return Instruction('VSTRUCT',dict(args,kind='lane',bytes=1,index=(q<<3)|(s<<2)|sz))
                if opcode==2 and not sz&1:
                    return Instruction('VSTRUCT',dict(args,kind='lane',bytes=2,index=(q<<2)|(s<<1)|(sz>>1)))
                if opcode==4 and sz==0:
                    return Instruction('VSTRUCT',dict(args,kind='lane',bytes=4,index=(q<<1)|s))
                if opcode==4 and sz==1 and not s:
                    return Instruction('VSTRUCT',dict(args,kind='lane',bytes=8,index=q))
                if opcode==6 and load and not s:
                    return Instruction('VSTRUCT',dict(args,kind='replicate',bytes=1<<sz,total=8<<q))
    # SIMD signed unscaled/pre/post-index and register offset B,H,S,D,Q.
    # SIMD destination and GPR base use distinct register banks.
    if w&0x3f200000==0x3c000000:
        opc=(w>>22)&3;size=1<<((w>>30)&3);mode=(w>>10)&3
        if mode!=2 and (opc<2 or size==1):
            if opc>=2:size=16
            return Instruction('VLDR' if opc&1 else 'VSTR',{'rt':rd,'rn':rn,'bytes':size,
                'offset':signed((w>>12)&511,9),'mode':mode})
    if w&0x3f200c00==0x3c200800:
        opc=(w>>22)&3;size=1<<((w>>30)&3);option=(w>>13)&7
        if option in (2,3,6,7) and (opc<2 or size==1):
            if opc>=2:size=16
            return Instruction('VLDR' if opc&1 else 'VSTR',{'rt':rd,'rn':rn,'bytes':size,
                'offset':0,'mode':2,'rm':(w>>16)&31,'option':option,
                'amount':size.bit_length()-1 if w&(1<<12) else 0})
    # SIMD unsigned immediate load/store: B,H,S,D,Q.
    if w&0x3f000000==0x3d000000:
        opc=(w>>22)&3; size=1<<((w>>30)&3)
        if opc<2 or size==1:
            if opc>=2:size=16
            return Instruction('VLDR' if opc&1 else 'VSTR',{'rt':rd,'rn':rn,'bytes':size,'offset':((w>>10)&0xfff)*size,'mode':2})
    # Exclusive register pairs, constrained-unpredictable overlaps rejected.
    key=w&0xbfff8000
    if key in (0x887f0000,0x887f8000):
        rt2=(w>>10)&31
        if rd!=rt2:
            return Instruction('LDAXP' if key==0x887f8000 else 'LDXP',
                {'rt':rd,'rt2':rt2,'rn':rn,'bytes':4<<(1 if w&(1<<30) else 0)})
    key=w&0xbfe08000
    if key in (0x88200000,0x88208000):
        rt2=(w>>10)&31;rs=(w>>16)&31
        if rs==31 or (rs not in (rd,rt2) and (rn==31 or rs!=rn)):
            return Instruction('STLXP' if key==0x88208000 else 'STXP',
                {'rt':rd,'rt2':rt2,'rn':rn,'rs':rs,'bytes':4<<(1 if w&(1<<30) else 0)})
    # Scalar exclusive and acquire/release memory operations (no LSE).
    key=w&0x3ffffc00;size=1<<((w>>30)&3)
    if key in (0x085f7c00,0x085ffc00,0x08dffc00,0x089ffc00):
        op={0x085f7c00:'LDXR',0x085ffc00:'LDAXR',0x08dffc00:'LDAR',0x089ffc00:'STLR'}[key]
        return Instruction(op,{'rt':rd,'rn':rn,'bytes':size})
    key=w&0x3fe0fc00
    if key in (0x08007c00,0x0800fc00):
        rs=(w>>16)&31
        if rs==31 or (rs!=rd and (rn==31 or rs!=rn)):
            return Instruction('STLXR' if key==0x0800fc00 else 'STXR',{'rt':rd,'rn':rn,'rs':rs,'bytes':size})
    if w&0xfffff0ff==0xd503305f:return Instruction('CLREX')
    if w&0xfffff0ff==0xd50330bf and ((w>>8)&3)!=0:return Instruction('DMB')
    if w==0xd503201f:return Instruction('NOP')
    if w==0xd503203f:return Instruction('YIELD')
    if w&0xffe0001f==0xd4000001:return Instruction('SVC',{'imm':(w>>5)&0xffff},'trap')
    return Instruction('UNSUPPORTED',{'word':w},'unsupported')
