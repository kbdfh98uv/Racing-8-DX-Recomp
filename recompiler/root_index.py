# SPDX-License-Identifier: GPL-3.0-or-later
"""Import private function-index hints; never certify reachability from hints."""
import csv
import hashlib
import json
from pathlib import Path
from inspect_image import require
from recover_targets import recognize_plt, RelocationIndex

MAX_INDEX_BYTES=32<<20
MAX_ROWS=500_000
MAX_METADATA_BYTES=1<<20

def read_root_index(directory, module, raw, image, policy="fde", *, include_ranges=False):
    require(policy in ("fde","all"),"invalid root policy")
    directory=Path(directory)/module
    meta=directory/"metadata.json"
    table=directory/"functions.tsv"
    require(meta.is_file() and not meta.is_symlink() and
            meta.stat().st_size<=MAX_METADATA_BYTES,"missing or oversized root metadata")
    require(table.is_file() and not table.is_symlink() and
            table.stat().st_size<=MAX_INDEX_BYTES,"missing or oversized function index")
    try:
        metadata=json.loads(meta.read_text(encoding="utf-8"))
    except (ValueError,UnicodeError) as exc:
        require(False,"invalid root metadata JSON")
    require(isinstance(metadata,dict) and metadata.get("module")==module and
            metadata.get("sha256_original")==hashlib.sha256(raw).hexdigest(),
            "root index identity mismatch")
    executable=[(s.va,s.va+len(s.data)) for s in image.segments if "x" in s.flags]
    def valid_range(start,end):
        return start%4==0 and end%4==0 and any(
            lo<=start<end<=hi for lo,hi in executable)
    def hex_address(s):
        require(isinstance(s,str) and 0<len(s)<=16 and
                all(c in "0123456789abcdefABCDEF" for c in s),"invalid root address")
        return int(s,16)
    roots=set(); seen=set(); verified=0; count=0; fde_ranges=[]
    with table.open(encoding="utf-8",newline="") as file:
        reader=csv.DictReader(file,delimiter="\t")
        require(reader.fieldnames is not None and
                len(set(reader.fieldnames))==len(reader.fieldnames) and
                {"address","end_inferred","end_fde_verified"}.issubset(reader.fieldnames),
                "invalid function index columns")
        for row in reader:
            count+=1
            require(count<=MAX_ROWS and None not in row and
                    all(v is not None for v in row.values()),"malformed function index row")
            start=hex_address(row["address"])
            end=hex_address(row["end_inferred"])
            require(valid_range(start,end),"function hint outside executable range")
            require(start not in seen,"duplicate function hint")
            seen.add(start)
            if row["end_fde_verified"]:
                fde_end=hex_address(row["end_fde_verified"])
                require(valid_range(start,fde_end),"FDE hint outside executable range")
                verified+=1
                if include_ranges:fde_ranges.append((start,fde_end))
                roots.add(start)
            elif policy=="all":
                roots.add(start)
    require(count>0,"empty function index")
    selected_functions=len(roots)
    # The archive records PLT entries separately from indexed functions.
    # Validate their real instructions and matching parsed relocation first.
    plt=directory/"plt.tsv"
    plt_count=0; plt_roots=set(); plt_gots=set()
    if plt.exists() or plt.is_symlink():
        require(plt.is_file() and not plt.is_symlink() and
                plt.stat().st_size<=MAX_INDEX_BYTES,"invalid PLT index")
        relocations=RelocationIndex(image.relocations)
        with plt.open(encoding="utf-8",newline="") as file:
            reader=csv.DictReader(file,delimiter="\t")
            require(reader.fieldnames is not None and
                    len(set(reader.fieldnames))==len(reader.fieldnames) and
                    {"address","got","symbol"}.issubset(reader.fieldnames),"invalid PLT columns")
            for row in reader:
                plt_count+=1
                require(plt_count<=MAX_ROWS and None not in row and
                        all(v is not None for v in row.values()),"malformed PLT row")
                start=hex_address(row["address"]); got=hex_address(row["got"])
                require(start not in plt_roots and got not in plt_gots,"duplicate PLT hint")
                entry=recognize_plt(image,start,relocations)
                require(entry is not None and entry["got"]==got and
                        image.symbols[entry["symbol_index"]]["name"]==row["symbol"],
                        "PLT hint does not match executable bytes and relocation")
                plt_roots.add(start);plt_gots.add(got)
    roots.update(plt_roots)
    info=dict(rows=count,fde_marked=verified,selected=len(roots),
              selected_functions=selected_functions,plt_entries=plt_count,
              policy=policy,provenance="external-hints-not-certified")
    if include_ranges:info["fde_ranges"]=fde_ranges
    return sorted(roots),info
