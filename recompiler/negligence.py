# SPDX-License-Identifier: GPL-3.0-or-later
"""Private, opt-in NEGLIGENCE profile input; never patch host machine code.

The catalog is supplied locally (JSON or original integration ZIP). It is
not vendored because it contains original title instruction words.
"""
import hashlib
import json
from pathlib import Path
import re
import struct
from zipfile import ZipFile, BadZipFile
from inspect_image import ImageError, LIMIT, parse, require
from recover_targets import RelocationIndex

MAX_CATALOG = 2 << 20
MAX_ARCHIVE = 16 << 20
MODULES = ('main', 'sdk')
ALIASES = {
    'visual-fix': 'Negligence_v0.9.1_Visual_Fix_Emulator/Negligence-Visual-Fix',
    'clay': 'Negligence_v0.6.0_Clay/Negligence-Clay',
    'ultimate-rc1': 'Negligence_v1.0.0_ULTIMATE_RC1/Negligence-Ultimate-RC1',
    'microlod-rc2': 'Negligence_v1.0.0_RC2_MicroLOD/Negligence-MicroLOD-RC2',
    'ultra-low': 'MK8DX_LowSpec_OpenSource_v0.1.0/Ultra-Low',
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def bounded_read(path, limit):
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), 'invalid NEGLIGENCE input file')
    with path.open('rb') as f:
        data = f.read(limit + 1)
    require(len(data) <= limit, 'NEGLIGENCE input exceeds size limit')
    return data


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, 'duplicate NEGLIGENCE JSON key')
        obj[key] = value
    return obj


def read_catalog(path):
    raw = bounded_read(path, MAX_ARCHIVE)
    if raw[:4] == b'PK\x03\x04':
        import io
        try:
            with ZipFile(io.BytesIO(raw)) as archive:
                members = [m for m in archive.infolist() if m.filename == 'integration/catalog.json']
                require(len(members) == 1 and members[0].file_size <= MAX_CATALOG,
                        'invalid NEGLIGENCE catalog ZIP member')
                with archive.open(members[0]) as f:
                    raw = f.read(MAX_CATALOG + 1)
        except (BadZipFile, RuntimeError, NotImplementedError) as exc:
            raise ImageError('invalid NEGLIGENCE catalog ZIP') from exc
    require(len(raw) <= MAX_CATALOG, 'NEGLIGENCE catalog exceeds size limit')
    try:
        doc = json.loads(raw, object_pairs_hook=unique_object)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ImageError('invalid NEGLIGENCE catalog JSON') from exc
    require(isinstance(doc, dict) and type(doc.get('schema')) is int and doc['schema'] == 1,
            'unsupported NEGLIGENCE catalog schema')
    require(doc.get('address_convention') == 'RVA from decompressed .text base; Atmosphere IPS offset = RVA + 0x100; little-endian 32-bit words',
            'unsupported NEGLIGENCE address convention')
    modules, profiles = doc.get('modules'), doc.get('profiles')
    require(isinstance(modules, dict) and set(modules) == set(MODULES), 'invalid NEGLIGENCE module set')
    require(isinstance(profiles, list) and 0 < len(profiles) <= 128, 'invalid NEGLIGENCE profile inventory')
    names = set()
    for profile in profiles:
        require(isinstance(profile, dict) and isinstance(profile.get('name'), str) and
                0 < len(profile['name']) <= 200 and profile['name'] not in names,
                'invalid or duplicate NEGLIGENCE profile')
        names.add(profile['name'])
    return doc, sha(raw)


def text_segment(image):
    text = [s for s in image.segments if 'x' in s.flags]
    require(image.kind == 'NSO0' and len(text) == 1 and text[0].name == 'text', 'invalid NEGLIGENCE NSO text')
    return text[0]


class Plan:
    def __init__(self, catalog, profile, exefs):
        doc, catalog_hash = read_catalog(catalog)
        require(isinstance(profile, str), 'NEGLIGENCE requires one explicit profile')
        profile = ALIASES.get(profile, profile)
        selected = next((p for p in doc['profiles'] if p['name'] == profile), None)
        require(selected is not None, 'unknown NEGLIGENCE profile')
        require('30fps' not in profile.lower(), 'NEGLIGENCE 30FPS profile is not a normal-speed optimization')
        records = selected.get('modules')
        require(isinstance(records, dict) and records and set(records) <= set(MODULES), 'invalid NEGLIGENCE patch modules')
        self.identities = doc['modules']
        self.words = {}
        self.manifest = dict(catalog_sha256=catalog_hash, profile=profile, modules={})
        # Stage and validate BOTH original modules before the caller starts
        # generation or publishes any modified image. Do not mutate inputs.
        for name in MODULES:
            identity = self.identities[name]
            require(isinstance(identity, dict) and all(isinstance(identity.get(k), str) and
                    re.fullmatch('[0-9a-f]{64}', identity[k]) for k in ('build_id','sha256_nso','sha256_text')) and
                    type(identity.get('text_rva')) is int and type(identity.get('text_size')) is int and
                    identity['text_rva'] >= 0 and 0 < identity['text_size'] <= LIMIT,
                    'invalid NEGLIGENCE module identity')
            rows = records.get(name, [])
            require(isinstance(rows, list) and len(rows) <= 4096, 'invalid NEGLIGENCE patch records')
            seen = set(); words = []
            for row in rows:
                require(isinstance(row, dict) and all(type(row.get(k)) is int for k in ('rva','expected','replacement')),
                        'invalid NEGLIGENCE patch word')
                rva, old, new = (row[k] for k in ('rva','expected','replacement'))
                require(8 <= rva <= identity['text_size']-4 and rva%4 == 0 and rva not in seen and
                        0 <= old <= 0xffffffff and 0 <= new <= 0xffffffff,
                        'invalid or overlapping NEGLIGENCE patch offset')
                seen.add(rva); words.append((rva, old, new))
            self.words[name] = tuple(sorted(words))
            raw = bounded_read(Path(exefs)/name, LIMIT)
            image = parse(raw)
            patched = self._patched(name, raw, image)
            self.manifest['modules'][name] = dict(original_sha256=identity['sha256_nso'],
                patched_text_sha256=sha(patched), records=len(words), changed_words=sum(old!=new for _,old,new in words))

    def _patched(self, name, raw, image):
        identity = self.identities[name]; text = text_segment(image)
        require(raw[0x40:0x60].hex() == identity['build_id'] and sha(raw) == identity['sha256_nso'],
                'NEGLIGENCE original NSO identity mismatch: '+name)
        require(text.va == identity['text_rva'] and len(text.data) == identity['text_size'] and
                sha(text.data) == identity['sha256_text'], 'NEGLIGENCE original text identity mismatch: '+name)
        relocs = RelocationIndex(image.relocations)
        mod0 = image.nso_mod0_link
        if mod0 is not None:
            require(not text.va <= mod0[1] < text.va+len(text.data), 'NEGLIGENCE dynamic table in text')
        out = bytearray(text.data)
        for rva, old, new in self.words[name]:
            pc = text.va+rva
            require(not relocs.overlap(pc,4) and (mod0 is None or pc+4<=mod0[0] or pc>=mod0[0]+28),
                    'NEGLIGENCE patch overlaps relocation or MOD0')
            require(struct.unpack_from('<I', text.data, rva)[0] == old, 'NEGLIGENCE original word mismatch: '+name)
            struct.pack_into('<I',out,rva,new)
        return bytes(out)

    def apply(self, name, raw, image):
        if name not in MODULES:
            return image
        patched = self._patched(name, raw, image)
        require(sha(patched) == self.manifest['modules'][name]['patched_text_sha256'], 'NEGLIGENCE patched identity mismatch')
        text_segment(image).data = patched
        return image


def selected_plan(catalog, profile, exefs):
    require((catalog is None) == (profile is None), 'NEGLIGENCE requires catalog and profile together')
    return None if catalog is None else Plan(catalog, profile, exefs)


def main():
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--catalog',required=True,type=Path)
    p.add_argument('--list',action='store_true',help='list profile names and record counts')
    p.add_argument('--exefs',type=Path)
    p.add_argument('--profile')
    a=p.parse_args()
    try:
        if a.list:
            require(a.exefs is None and a.profile is None,'--list does not select a profile')
            doc,_=read_catalog(a.catalog)
            aliases={v:k for k,v in ALIASES.items()}
            for profile in doc['profiles']:
                name=profile['name']
                print(name+(' ['+aliases[name]+']' if name in aliases else '')+
                      (' (excluded: 30FPS)' if '30fps' in name.lower() else ''))
        else:
            require(a.exefs is not None and a.profile is not None,'validation requires --exefs and --profile')
            print(json.dumps(Plan(a.catalog,a.profile,a.exefs).manifest,sort_keys=True,indent=2))
    except (OSError,ValueError) as exc:p.exit(2,f'negligence: {exc}\n')

if __name__=='__main__':main()
