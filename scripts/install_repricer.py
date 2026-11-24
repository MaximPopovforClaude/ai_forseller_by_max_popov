"""Install offline pricing rules from a local checkout of Estetica-Arte/wb-repricer."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import tokenize

ROOT = Path(__file__).resolve().parents[1]


def build(directory):
    manifest = json.loads((ROOT/'scripts/repricer-rules.json').read_text())
    code = []
    for name, module in manifest.items():
        raw = (directory/name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != module['sha256']:
            raise ValueError(f'Версия {name} отличается от указанной в docs/REPRICER.md')
        source = raw.decode('utf-8')
        lines = source.splitlines()
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                i = token.start[0] - 1
                lines[i] = lines[i][:token.start[1]]
        for step in module['steps']:
            if isinstance(step, str):
                code.append(step)
                continue
            start, size, indent = step
            for line in lines[start-1:start-1+size]:
                line = line.rstrip()
                if line:
                    line = ' '*indent + line if indent >= 0 else line[-indent:]
                code.append(line + '\n')
        code.append('\n')
    content = ''.join(code)
    compile(content, 'repricer-rules', 'exec')
    return content


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('upstream', type=Path)
    content = build(parser.parse_args().upstream)
    dest = ROOT/'stometric/_repricer_rules.py'
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=dest.parent, delete=False) as tmp:
        tmp.write(content)
    os.replace(tmp.name, dest)
    print('Расчётные правила репрайсера установлены.')


if __name__ == '__main__':
    main()
