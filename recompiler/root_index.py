# SPDX-License-Identifier: GPL-3.0-or-later
"""Import private function-index hints; never certify reachability from hints."""
import csv
import hashlib
import json
from pathlib import Path
from inspect_image import require

MAX_INDEX_BYTES=32<<20
MAX_ROWS=500_000
MAX_METADATA_BYTES=1<<20

def read_root_index(directory, module, raw, image, policy="fde"):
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
    roots=set(); seen=set(); verified=0; count=0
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
                roots.add(start)
            elif policy=="all":
                roots.add(start)
    require(count>0,"empty function index")
    return sorted(roots),dict(rows=count,fde_marked=verified,selected=len(roots),
                             policy=policy,provenance="external-hints-not-certified")
