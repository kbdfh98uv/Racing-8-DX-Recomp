# SPDX-License-Identifier: GPL-3.0-or-later
import sys
from pathlib import Path
s=Path(sys.argv[1]).read_text()
a=s.index('typedef struct RecompHostMem {'); b=s.index('} GuestContext;',a)+len('} GuestContext;')
fm=s.split('inline const char* FastmemContextFieldsH() {',1)[1].split('R"RT(',1)[1].split(')RT"',1)[0]
fields=s[a:b].replace(')RT" + (fastmem ? FastmemContextFieldsH() : "") + R"RT(',fm)
assert 'R"RT' not in fields and 'fm_limit' in fields
ctx='x pc n z c v mem mem_size mem_base_vaddr halted pending_svc vreg tpidr_el0 host_mem tpidrro_el0 fpcr fpsr chain_budget fm_reserved fm_table fm_limit'.split()
mem='user load store excl_load excl_store clear_excl read_cntpct excl_load_pair excl_store_pair page_entries page_entry_stride page_bits pointer_mask address_space_max guard_generation'.split()
pins=', '.join('offsetof(GuestContext, '+f+')' for f in ctx)+', offsetof(GuestContext, save_dir), '+', '.join('offsetof(RecompHostMem, '+f+')' for f in mem)+', sizeof(RecompHostMem)'
Path(sys.argv[2]).write_text('#include <stdint.h>\n#include <stddef.h>\n'+fields+'\nconst size_t fixture_offsets[]={'+pins+'};\n'+'''void fixture_run(void* raw){
    GuestContext* c=(GuestContext*)raw;
    c->x[0]=c->host_mem->load(c->host_mem->user,c->x[1],8);
    c->host_mem->store(c->host_mem->user,c->x[1]+8,8,c->x[0]+1);
    c->vreg[31][1]^=0x1122334455667788ULL;
    c->n=1;c->z=0;c->c=1;c->v=0;
    c->fpcr=0x400000;c->fpsr=0x10;
    c->pending_svc=0x12;c->pc+=4;c->chain_budget--;
}
''')
