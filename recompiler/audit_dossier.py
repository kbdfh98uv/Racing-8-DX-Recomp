# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-check private MAIN/ExeFS dossier evidence; never seed or certify CFG."""
import argparse
import csv
import hashlib
import io
import json
import struct
import zipfile
from collections import Counter
from pathlib import Path

PREFIX = 'exefs_integration/'


def need(ok, message):
    if not ok:
        raise ValueError(message)


def read(z, name, limit=32 << 20):
    matches = [i for i in z.infolist() if i.filename == name]
    need(len(matches) == 1 and matches[0].file_size <= limit, 'invalid archive member: ' + name)
    return z.read(matches[0])


def rows(z, name):
    return csv.DictReader(io.StringIO(read(z, name).decode('utf-8')), delimiter='\t')


def hx(s):
    return int(s, 16)


def unique(items):
    out = {}
    for key, value in items:
        need(key not in out, 'duplicate evidence key')
        out[key] = value
    return out


def direct_target(text, pc, link=None):
    need(pc % 4 == 0 and 0 <= pc <= len(text) - 4, 'branch outside text')
    word, = struct.unpack_from('<I', text, pc)
    need(word & 0x7c000000 == 0x14000000, 'not B/BL')
    if link is not None:
        need(bool(word >> 31) == link, 'unexpected branch link bit')
    imm = word & 0x3ffffff
    return pc + 4 * ((imm ^ (1 << 25)) - (1 << 25))


def plt_got(text, pc):
    need(pc % 4 == 0 and 0 <= pc <= len(text) - 16, 'PLT outside text')
    a, l, d, b = struct.unpack_from('<4I', text, pc)
    need(a & 0x9f00001f == 0x90000010 and l & 0xffc003ff == 0xf9400211
         and d & 0xffc003ff == 0x91000210 and b == 0xd61f0220, 'unexpected PLT encoding')
    imm = ((a >> 29) & 3) | (((a >> 5) & 0x7ffff) << 2)
    page = (pc & ~4095) + (((imm ^ (1 << 20)) - (1 << 20)) << 12)
    off = ((l >> 10) & 0xfff) * 8
    need(off == (d >> 10) & 0xfff, 'PLT offsets disagree')
    return page + off


def compare_cfg(report, digests, expected):
    need(report['format'] == 'kart-exefs-audit-1' and report['strict_cfg'] is True
         and report['relocation_preflight']['status'] == 'validated', 'strict relocation audit required')
    identities = unique((m['name'], m['input_sha256']) for m in report['modules'] if m['status'] != 'error')
    need(identities == digests and report['modules_error'] == 0, 'CFG input identities differ')
    sites = unique((r['pc'], r) for r in report['initial_plt_targets'] if r['module'] == 'main')
    counts = Counter()
    for pc, (module, target) in expected.items():
        row = sites.get(pc)
        if row is None:
            counts['missing_site'] += 1
        elif (row.get('target_module'), row.get('target_pc')) != (module, target):
            counts['initial_target_mismatch'] += 1
        else:
            status = row.get('target_lowering')
            need(status in ('supported', 'unlowered', 'unknown', 'not-decoded'), 'invalid CFG lowering status')
            counts[status] += 1
    return dict(counts)


def audit(main, exefs, cfg_report=None):
    raw = read(exefs, PREFIX + 'original/main')
    need(raw == read(main, 'nso_extraction/main.nso'), 'MAIN bytes differ')
    meta = json.loads(read(main, 'input/metadata.json'))
    need(hashlib.sha256(raw).hexdigest() == meta['sha256'] and raw[:4] == b'NSO0', 'MAIN identity mismatch')
    need(raw[0x40:0x60].hex() == meta['build_id'], 'Build ID mismatch')
    text = read(exefs, PREFIX + 'linked/main/text.bin')
    need(len(raw) >= 0x100 and struct.unpack_from('<I', raw, 12)[0] & 8
         and struct.unpack_from('<II', raw, 20) == (0, len(text))
         and hashlib.sha256(text).digest() == raw[0xa0:0xc0], 'text hash or layout mismatch')
    fde = unique((hx(r['start']), int(r['size'])) for r in rows(main, 'input/functions.tsv'))
    linked = unique((hx(r['rva']), int(r['size'])) for r in rows(exefs, PREFIX + 'linked/main/functions_fde.tsv'))
    need(fde == linked and len(fde) == meta['functions_fde'], 'FDE inventories differ')
    coverage = unique((hx(r['rva']), int(r['size'])) for r in rows(main, 'coverage_merged.tsv'))
    need(coverage == fde, 'pseudocode inventory differs from FDEs')
    imports = unique((int(r['index']), r) for r in rows(exefs, PREFIX + 'linked/imports.tsv') if r['module'] == 'main')
    reloc = unique((hx(r['rva']), r) for r in rows(exefs, PREFIX + 'linked/relocations.tsv') if r['module'] == 'main')
    plt = unique((hx(r['address']), r['symbol']) for r in rows(main, 'input/plt.tsv'))
    report = json.loads(read(exefs, PREFIX + 'linked/link_report.json'))
    modules = report['modules']
    provider_entries = {}
    provider_fdes = {}
    provider_text_sizes = {}
    digests = {}
    expected_targets = {}
    need(set(modules) == {'rtld', 'main', 'subsdk0', 'sdk'}, 'unexpected module inventory')
    for name in sorted(modules):
        module = modules[name]
        original = read(exefs, PREFIX + 'original/' + name)
        code = read(exefs, PREFIX + 'linked/' + name + '/text.bin')
        need(len(original) >= 0x100 and original[:4] == b'NSO0'
             and hashlib.sha256(original).hexdigest() == module['sha256']
             and original[0x40:0x60].hex() == module['build_id']
             and struct.unpack_from('<I', original, 12)[0] & 8
             and struct.unpack_from('<II', original, 20) == (0, len(code))
             and hashlib.sha256(code).digest() == original[0xa0:0xc0], 'provider identity or text mismatch')
        digests[name] = module['sha256']
        provider_text_sizes[name] = len(code)
        provider_entries[name] = {(r['name'], int(r['value']))
                                  for r in rows(exefs, PREFIX + 'linked/' + name + '/symbols.tsv')
                                  if int(r['section']) != 0 and int(r['info']) & 15 == 2}
        provider_fdes[name] = {hx(r['rva']) for r in rows(exefs, PREFIX + 'linked/' + name + '/functions_fde.tsv')}
    providers = Counter()
    provider_targets = Counter()
    for pc, symbol in plt.items():
        r = reloc[plt_got(text, pc)]
        imp = imports[int(r['index'])]
        need(int(r['type']) == 1026 and imp['symbol'] == symbol and r['status'] == imp['status']
             and hx(r['value']) == hx(imp['address']) + int(r['addend']), 'PLT relocation/import mismatch')
        providers[imp['status']] += 1
        if imp['status'] == 'unique':
            name = imp['provider']
            target = hx(imp['address']) - hx(modules[name]['base'])
            need((symbol, target) in provider_entries[name] and target % 4 == 0
                 and 0 <= target <= provider_text_sizes[name] - 4, 'provider function evidence mismatch')
            expected_targets[pc] = (name, target)
            category = 'fde_start' if target in provider_fdes[name] else 'non_fde_function_symbol'
            provider_targets[name + ':' + category] += 1
    counts = Counter()
    for r in rows(main, 'input/calls.tsv'):
        kind = r['kind']
        if kind == 'indirect':
            counts['indirect_reported_not_verified'] += 1
            continue
        pc, target = hx(r['instruction']), hx(r['target'])
        need(direct_target(text, pc, True) == target, 'direct call target mismatch')
        need((kind == 'fde' and target in fde) or (kind == 'plt' and plt.get(target) == r['symbol_or_register']), 'call destination inventory mismatch')
        counts[kind + '_calls_verified'] += 1
    for r in rows(main, 'input/external_branches.tsv'):
        need(direct_target(text, hx(r['instruction'])) == hx(r['target']), 'external branch target mismatch')
        counts['external_branches_verified'] += 1
    result = dict(fde_ranges=len(fde), plt_entries=len(plt), plt_initial_provider_status=dict(providers),
                  plt_provider_entry_evidence=dict(provider_targets), call_evidence=dict(counts),
                  cfg_complete=False, production_ready=False)
    if cfg_report is not None:
        result['strict_cfg_initial_target_comparison'] = compare_cfg(cfg_report, digests, expected_targets)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('main_dossier'); p.add_argument('exefs_dossier')
    p.add_argument('--cfg-report', type=Path, help='private strict audit_exefs JSON with relocation preflight (optional)')
    a = p.parse_args()
    try:
        cfg_report = None
        if a.cfg_report is not None:
            need(a.cfg_report.is_file() and a.cfg_report.stat().st_size <= 256 << 20, 'CFG report too large or missing')
            with a.cfg_report.open(encoding='utf-8') as stream:
                cfg_report = json.load(stream)
        with zipfile.ZipFile(a.main_dossier) as m, zipfile.ZipFile(a.exefs_dossier) as e:
            result = audit(m, e, cfg_report)
        print(json.dumps(result, indent=2, sort_keys=True))
        comparison = result.get('strict_cfg_initial_target_comparison', {})
        return 1 if comparison.get('missing_site') or comparison.get('initial_target_mismatch') else 0
    except (ValueError, KeyError, TypeError, OSError, struct.error, zipfile.BadZipFile, csv.Error):
        p.exit(2, 'private dossier verification failed\n')


if __name__ == '__main__':
    raise SystemExit(main())
