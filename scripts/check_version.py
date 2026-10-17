"""Reject mixed package, UI, native installer and release-tag versions."""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def check_version(root: Path = ROOT, tag: str | None = None) -> str:
    module = ast.parse((root / 'studio/version.py').read_text(encoding='utf-8'))
    version = next(ast.literal_eval(node.value) for node in module.body
                   if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == '__version__' for target in node.targets))
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('Release version must contain three numeric components')
    expected = {'pyproject.toml': tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']}
    lock = tomllib.loads((root / 'uv.lock').read_text(encoding='utf-8'))
    expected['uv.lock'] = next(row['version'] for row in lock['package'] if row['name'] == 'felinema')
    for name in ('frontend/package.json', 'frontend/package-lock.json'):
        data = json.loads((root / name).read_text(encoding='utf-8'))
        expected[name] = data['version']
        if 'packages' in data: expected[name + ':root'] = data['packages']['']['version']
    info = (root / 'desktop/version_info.txt').read_text(encoding='utf-8')
    for name in ('FileVersion', 'ProductVersion'):
        expected['native:' + name] = re.search(r"StringStruct\('" + name + r"', '([^']+)'\)", info)[1]
    native = tuple(map(int, version.split('.'))) + (0,)
    for name in ('filevers', 'prodvers'):
        actual = ast.literal_eval(re.search(name + r'=(\([^)]*\))', info)[1])
        if actual != native: raise ValueError('Native numeric version differs: ' + name)
    expected['installer'] = re.search(r'#define AppVersion "([^"]+)"', (root / 'desktop/installer.iss').read_text(encoding='utf-8'))[1]
    for name, actual in expected.items():
        if actual != version: raise ValueError(f'Version mismatch in {name}: {actual} != {version}')
    for name in ('app', 'build', 'install', 'installer_progress'):
        tree = ast.parse((root / f'desktop/{name}.py').read_text(encoding='utf-8'))
        if not any(isinstance(node, ast.ImportFrom) and node.module == 'studio.version'
                   and any(alias.name == '__version__' and alias.asname == 'VERSION' for alias in node.names) for node in tree.body):
            raise ValueError('Desktop version must use the central source: ' + name)
    frontend = (root / 'frontend/src/main.tsx').read_text(encoding='utf-8')
    if 'import { version as appVersion } from "../package.json"' not in frontend or 'FELINEMA {appVersion}' not in frontend:
        raise ValueError('Frontend version must use package.json')
    if tag is not None and tag != 'v' + version:
        raise ValueError(f'Release tag {tag} does not match v{version}')
    return version


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag')
    args = parser.parse_args()
    print(check_version(tag=args.tag))
