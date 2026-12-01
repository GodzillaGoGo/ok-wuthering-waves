"""Group failure evidence without sending logs/screenshots to a model."""
import argparse
from collections import defaultdict
import json
from pathlib import Path


def summarize(folder):
    summary = json.loads((folder/'summary.json').read_text(encoding='utf-8'))
    groups = defaultdict(list)
    for row in summary['failures']:
        groups[row['fingerprint']].append(row)
    return dict(status=summary['status'], groups=[dict(fingerprint=k, count=len(v),
        examples=[dict(test=r['test'], module=r['module'], log=r['log'], detail=r.get('detail', '')[-1500:]) for r in v[:3]]) for k,v in groups.items()])


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('artifact_directory', type=Path)
    print(json.dumps(summarize(p.parse_args().artifact_directory), ensure_ascii=False, indent=2))
